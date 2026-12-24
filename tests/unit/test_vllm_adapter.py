"""The vLLM adapter against a fake vLLM (no container): identity, loopback, grant, bounds."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters import AdapterCanceled, AdapterRefused
from pel_core.adapters.vllm import PROFILE, VllmAdapter
from pel_core.jobs.grants import SignedGrant

GRANT = SignedGrant(grant_id="xg-test", key_id="k", body_canonical="{}", signature="s")
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["intent"],
    "properties": {"intent": {"type": "string", "enum": ["aggregate", "other"]}},
}
REQUEST = {
    "messages": [{"role": "user", "content": "average engineering salary"}],
    "output_schema": SCHEMA,
    "schema_name": "probe",
    "max_output_tokens": 64,
}


def fake(
    models: list[dict[str, Any]] | None = None,
    seen: list[dict[str, Any]] | None = None,
    status: int = 200,
) -> httpx2.MockTransport:
    listed = (
        models
        if models is not None
        else [{"id": "qwen4-35b-a3b-fp8", "root": "/models/qwen4-35b-a3b-fp8"}]
    )

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/health":
            return httpx2.Response(status)
        if request.url.path == "/v1/models":
            return httpx2.Response(200, json={"data": listed})
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.content)
            if seen is not None:
                seen.append(body)
            reply = {
                "choices": [{"message": {"content": json.dumps({"intent": "aggregate"})}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 5},
            }
            return httpx2.Response(200, json=reply)
        return httpx2.Response(404)

    return httpx2.MockTransport(handler)


def adapter(**kwargs: Any) -> VllmAdapter:
    return VllmAdapter(transport=kwargs.pop("transport", fake()), **kwargs)


@pytest.mark.parametrize(
    "url", ["http://localhost:8000", "http://10.0.0.2:8000", "https://127.0.0.1:8000"]
)
def test_loopback_only(url: str) -> None:
    with pytest.raises(ValueError, match="loopback"):
        VllmAdapter(base_url=url)


def test_healthy_only_when_the_reviewed_model_is_served() -> None:
    assert adapter().health().healthy
    assert adapter(transport=fake(status=503)).health().detail == "not_ready"
    for wrong in (
        [{"id": "qwen4-35b-a3b-fp8", "root": "/models/something-else"}],
        [{"id": "other-model", "root": "/models/qwen4-35b-a3b-fp8"}],
        [
            {"id": "qwen4-35b-a3b-fp8", "root": "/models/qwen4-35b-a3b-fp8"},
            {"id": "x", "root": "/x"},
        ],
        [],
    ):
        assert adapter(transport=fake(models=wrong)).health().detail == "model_identity_mismatch"


def test_structured_generation_uses_the_served_model_with_thinking_off() -> None:
    seen: list[dict[str, Any]] = []
    out = adapter(transport=fake(seen=seen)).execute("llm.structured", REQUEST, GRANT).output
    assert out["content"] == {"intent": "aggregate"}
    assert out["model_id"] == "qwen4-35b-a3b-fp8"
    assert seen[0]["model"] == "qwen4-35b-a3b-fp8"
    assert seen[0]["chat_template_kwargs"] == {"enable_thinking": False}
    assert seen[0]["response_format"]["type"] == "json_schema"


@pytest.mark.parametrize(
    ("operation", "parameters", "grant", "reason"),
    [
        ("llm.structured", REQUEST, None, "no_grant"),
        ("llm.complete", REQUEST, GRANT, "unknown_operation"),  # llm.chat is real since F2
        ("llm.structured", {**REQUEST, "max_output_tokens": 100_000}, GRANT, "invalid_parameters"),
        (
            "llm.structured",
            {**REQUEST, "messages": [{"role": "assistant", "content": "x"}]},
            GRANT,
            "invalid_parameters",
        ),
        ("llm.structured", {**REQUEST, "model": "other"}, GRANT, "invalid_parameters"),
    ],
)
def test_refusals(operation: str, parameters: dict[str, Any], grant: Any, reason: str) -> None:
    seen: list[dict[str, Any]] = []
    with pytest.raises(AdapterRefused, match=reason):
        adapter(transport=fake(seen=seen)).execute(operation, parameters, grant)
    assert seen == []


def test_a_requested_cancellation_is_honoured_before_the_call() -> None:
    seen: list[dict[str, Any]] = []
    with pytest.raises(AdapterCanceled):
        adapter(transport=fake(seen=seen)).execute(
            "llm.structured", REQUEST, GRANT, should_cancel=lambda: True
        )
    assert seen == []


def test_compatibility_needs_the_reviewed_hashes_and_the_weights(tmp_path: Path) -> None:
    assert adapter(weights=tmp_path).check_compatibility().reasons == ("weights_missing",)
    (tmp_path / "config.json").write_text("{}")
    assert adapter(weights=tmp_path).check_compatibility().compatible
    profile = tmp_path / "profile.sh"
    profile.write_text("")
    report = adapter(weights=tmp_path, profile=profile).check_compatibility()
    assert report.reasons == ("reviewed_hashes_missing",)


def test_the_profile_is_hardened() -> None:
    text = PROFILE.read_text()
    for flag in (
        '-p "127.0.0.1:${PORT}:8000"',
        '--user "$(id -u):$(id -g)"',
        "--read-only",
        "--cap-drop ALL",
        "no-new-privileges:true",
        "--pids-limit",
        '--network "$NETWORK"',
        "enable_ip_masquerade=false",
        ':/models/$SERVED:ro"',
        "HF_HUB_OFFLINE=1",
        "sha256sum --check",
        "vllm/vllm-openai@sha256:",
    ):
        assert flag in text, flag
    assert "--privileged" not in text.replace("no --privileged", "")
    assert "--ipc=host" not in text.replace("no --ipc=host", "")
