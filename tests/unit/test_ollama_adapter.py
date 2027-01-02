"""The Ollama adapter against a fake Ollama (no container): identity, allowlist, bounds, grants."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters import AdapterRefused
from pel_core.adapters.ollama import WARM_UP, OllamaAdapter, load_lock
from pel_core.jobs.grants import SignedGrant

GRANT = SignedGrant(grant_id="xg-test", key_id="k", body_canonical="{}", signature="s")
LOCK: dict[str, dict[str, Any]] = {
    "qwen4:35b-a3b": {
        "manifest_sha256": "a" * 64,
        "layers": {"model": "sha256:1", "projector": "sha256:2"},
    },
    "nomic-embed-text:latest": {"manifest_sha256": "b" * 64, "layers": {"model": "sha256:3"}},
}


def fake(
    served: dict[str, str] | None = None, seen: list[dict[str, Any]] | None = None
) -> httpx2.MockTransport:
    served = served if served is not None else {k: v["manifest_sha256"] for k, v in LOCK.items()}

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/version":
            return httpx2.Response(200, json={"version": "0.40.25"})
        if request.url.path == "/api/tags":
            return httpx2.Response(
                200, json={"models": [{"name": n, "digest": d} for n, d in served.items()]}
            )
        body = json.loads(request.content)
        if seen is not None:
            seen.append({"path": request.url.path, **body})
        if request.url.path == "/api/chat":
            lines = [{"message": {"content": piece}, "done": False} for piece in ("2", "0", "4")]
            lines.append(
                {
                    "message": {"content": ""},
                    "done": True,
                    "eval_count": 3,
                    "prompt_eval_count": 10,
                    "total_duration": 5_000_000,
                }
            )
            return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())
        if request.url.path == "/api/embed":
            return httpx2.Response(200, json={"embeddings": [[0.1, 0.2]] * len(body["input"])})
        return httpx2.Response(404)

    return httpx2.MockTransport(handler)


def adapter(**kwargs: Any) -> OllamaAdapter:
    return OllamaAdapter(lock=LOCK, transport=kwargs.pop("transport", fake()), **kwargs)


def chat(model: str = "qwen4:35b-a3b", **extra: Any) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": "12*17", **extra}]}


def test_the_repository_lock_lists_the_approved_models() -> None:
    lock = load_lock()
    assert set(lock) == {"nomic-embed-text:latest", "qwen4:35b-a3b"}
    assert "projector" in lock["qwen4:35b-a3b"]["layers"]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11435",
        "http://10.0.0.2:11435",
        "https://127.0.0.1:11435",
        "http://127.0.0.1:11435/api",
        "http://ollama.com",
    ],
)
def test_loopback_only(url: str) -> None:
    with pytest.raises(ValueError, match="loopback"):
        OllamaAdapter(base_url=url, lock=LOCK)


def test_healthy_only_when_every_model_matches_its_digest() -> None:
    assert adapter().health().healthy
    swapped = {"qwen4:35b-a3b": "f" * 64, "nomic-embed-text:latest": "b" * 64}
    status = adapter(transport=fake(served=swapped)).health()
    assert (status.healthy, status.detail) == (False, "model_identity_mismatch")
    assert adapter(transport=fake(served={})).verified_models() == set()


def test_chat_sends_only_bounded_fields_and_returns_typed_output() -> None:
    seen: list[dict[str, Any]] = []
    out = adapter(transport=fake(seen=seen)).execute("ollama.chat", chat(), GRANT).output
    assert out == {
        "text": "204",
        "model": "qwen4:35b-a3b",
        "prompt_tokens": 10,
        "completion_tokens": 3,
        "total_seconds": 0.005,
        # F2 (ADR-0034): timed like the other engines, in this process.
        "latency_seconds": out["latency_seconds"],
        "first_token_seconds": out["first_token_seconds"],
    }
    assert 0 <= out["first_token_seconds"] <= out["latency_seconds"]
    assert seen[0]["stream"] is True
    assert set(seen[0]) == {"path", "model", "messages", "stream", "think", "options"}


@pytest.mark.parametrize(
    ("operation", "parameters", "reason"),
    [
        ("ollama.chat", chat("llama3.1:latest"), "model_not_allowed"),
        ("ollama.chat", chat("nomic-embed-text:latest", images=["aGk="]), "model_has_no_vision"),
        ("ollama.chat", {**chat(), "max_tokens": 100_000}, "invalid_parameters"),
        (
            "ollama.chat",
            {**chat(), "messages": [{"role": "tool", "content": "x"}]},
            "invalid_parameters",
        ),
        ("ollama.chat", {**chat(), "keep_alive": -1}, "invalid_parameters"),
        (
            "ollama.embed",
            {"model": "nomic-embed-text:latest", "input": ["x"] * 65},
            "invalid_parameters",
        ),
        ("ollama.pull", {"model": "tinyllama:latest"}, "unknown_operation"),
        ("ollama.delete", {"model": "qwen4:35b-a3b"}, "unknown_operation"),
    ],
)
def test_refusals(operation: str, parameters: dict[str, Any], reason: str) -> None:
    with pytest.raises(AdapterRefused, match=reason):
        adapter().execute(operation, parameters, GRANT)


def test_no_grant_no_call() -> None:
    seen: list[dict[str, Any]] = []
    with pytest.raises(AdapterRefused, match="no_grant"):
        adapter(transport=fake(seen=seen)).execute("ollama.chat", chat(), None)
    assert seen == []


def test_embeddings_and_vision_requests() -> None:
    a = adapter()
    assert a.execute(
        "ollama.embed", {"model": "nomic-embed-text:latest", "input": ["a", "b"]}, GRANT
    ).output["embeddings"] == [[0.1, 0.2], [0.1, 0.2]]
    assert a.execute("ollama.chat", chat(images=["aGk="]), GRANT).output["text"] == "204"


def test_profile_is_reviewed_and_has_no_internet_route() -> None:
    profile = (
        Path(__file__).resolve().parents[2] / "deploy" / "model-profiles" / "ollama.sh"
    ).read_text()
    assert "enable_ip_masquerade=false" in profile
    assert '-p "127.0.0.1:${PORT}:11434"' in profile
    assert "--cap-drop ALL" in profile
    assert '-v "$MODELS:/models:ro"' in profile
    assert "ollama/ollama@sha256:" in profile
    assert "curl -fsSL https://ollama.com/install.sh" not in profile


def test_cancellation_is_seen_between_tokens() -> None:
    from pel_core.adapters import AdapterCanceled

    calls = iter([False, True])
    with pytest.raises(AdapterCanceled):
        adapter().execute("ollama.chat", chat(), GRANT, should_cancel=lambda: next(calls))


def test_a_backend_error_line_is_refused() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/chat":
            return httpx2.Response(200, content=b'{"error": "model crashed"}')
        return httpx2.Response(404)

    with pytest.raises(AdapterRefused, match="backend_error"):
        adapter(transport=httpx2.MockTransport(handler)).execute("ollama.chat", chat(), GRANT)


def test_preload_warms_up_with_a_fixed_text_and_only_when_it_is_not_loaded() -> None:
    sent: list[dict[str, Any]] = []
    loaded: list[str] = []

    def serve(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/ps":
            return httpx2.Response(200, json={"models": [{"name": n} for n in loaded]})
        sent.append({"path": request.url.path, **json.loads(request.content)})
        loaded.append("qwen4:35b-a3b")
        return httpx2.Response(200, json={"done": True, "done_reason": "load"})

    a = adapter(transport=httpx2.MockTransport(serve))
    assert a.preload("qwen4:35b-a3b") is True
    assert a.preload("qwen4:35b-a3b") is False
    assert sent[0] == {
        "path": "/api/chat", "model": "qwen4:35b-a3b", "messages": [], "stream": False,
    }  # fmt: skip
    (warm,) = sent[1:]  # the first real request is the slow one: the gateway makes it itself
    assert warm["messages"] == [{"role": "user", "content": WARM_UP}]
    assert warm["think"] is False
    assert warm["options"]["num_predict"] <= 16
    assert 4_000 < len(WARM_UP) < 12_000
    with pytest.raises(AdapterRefused, match="model_not_allowed"):
        a.preload("llama3.1:latest")


def test_the_gateway_alone_decides_how_long_a_model_stays() -> None:
    root = Path(__file__).resolve().parents[2] / "deploy"
    assert "OLLAMA_KEEP_ALIVE=-1" in (root / "model-profiles" / "ollama.sh").read_text()
    k3s = (root / "k3s" / "apps" / "ollama.yaml").read_text()
    assert '{name: OLLAMA_KEEP_ALIVE, value: "-1"}' in k3s
