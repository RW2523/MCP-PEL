"""P5.2: analyze_image over HTTP with real tokens and the artifact store; Ollama is a fake."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.pngtools import chunk, solid
from tests.services.conftest import LiveReal, Tokens, serve

pytestmark = pytest.mark.services
LOCK = {
    "qwen4:35b-a3b": {"manifest_sha256": "a" * 64, "layers": {"model": "x", "projector": "y"}},
    "nomic-embed-text:latest": {"manifest_sha256": "b" * 64, "layers": {"model": "z"}},
}


class FakeVision:
    def __init__(self) -> None:
        self.reply: Any = {
            "caption": "A red square.",
            "objects": ["square"],
            "has_visible_text": False,
        }
        self.images: list[bytes] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/version":
            return httpx2.Response(200, json={"version": "0.40.25"})
        if request.url.path == "/api/tags":
            models = [{"name": n, "digest": e["manifest_sha256"]} for n, e in LOCK.items()]
            return httpx2.Response(200, json={"models": models})
        body = json.loads(request.content)
        for message in body["messages"]:
            self.images.extend(base64.b64decode(i) for i in message.get("images", []))
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply)
        lines = [
            {"message": {"content": text}, "done": False},
            {"message": {"content": ""}, "done": True, "eval_count": 5},
        ]
        return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


@pytest.fixture
def vision() -> FakeVision:
    return FakeVision()


@pytest.fixture
def live_vision(real_settings: Settings, vision: FakeVision) -> Iterator[LiveReal]:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK,
        transport=httpx2.MockTransport(vision),
        profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )
    yield from serve(build_real_gateway(real_settings, adapters={"ollama": adapter}), real_settings)


def upload(live: LiveReal, token: str, data: bytes, **extra: Any) -> str:
    arguments = {"media_type": "image/png", "content_base64": base64.b64encode(data).decode()}
    stored = live.call(token, "store_artifact", {**arguments, **extra})
    assert stored.get("isError") is not True, stored
    return str(stored["structuredContent"]["artifact_id"])


def analyze(live: LiveReal, token: str, artifact_id: str) -> dict[str, Any]:
    body = live.call(token, "analyze_image", {"artifact_id": artifact_id})["structuredContent"]
    deadline = time.monotonic() + 20
    while body.get("state") not in {"succeeded", "failed"}:
        assert "code" not in body, body
        assert time.monotonic() < deadline, body
        time.sleep(0.1)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    if body["state"] == "succeeded" and "result" not in body:
        body = live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return dict(body)


def test_an_owner_gets_a_bounded_description_of_a_clean_copy(
    live_vision: LiveReal, tokens: Tokens, vision: FakeVision
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    image = solid(16, 16, (220, 20, 20))
    with_metadata = image[:-12] + chunk(b"tEXt", b"Comment\x00PELCANARY") + image[-12:]
    artifact = upload(live_vision, token, with_metadata)
    body = analyze(live_vision, token, artifact)
    assert body["state"] == "succeeded", body
    assert body["result"] == {
        "artifact_id": artifact,
        "task": "describe",
        "caption": "A red square.",
        "objects": ["square"],
        "has_visible_text": False,
    }
    assert vision.images == [image]  # the model saw the stripped copy only


def test_someone_elses_or_a_missing_image_reads_as_not_found(
    live_vision: LiveReal, tokens: Tokens
) -> None:
    owner = tokens.password("pel-test-runner", "analyst-a")
    artifact = upload(live_vision, owner, solid(8, 8, (0, 0, 255)))
    other = tokens.password("pel-test-runner", "employee-a")
    for token, handle in ((other, artifact), (owner, "art-" + "0" * 32)):
        reply = live_vision.call(token, "analyze_image", {"artifact_id": handle})
        assert reply["structuredContent"]["code"] == "POLICY_DENIED"


def test_restricted_labels_are_not_described(live_vision: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    artifact = upload(live_vision, token, solid(8, 8, (0, 255, 0)), label="L3")
    body = analyze(live_vision, token, artifact)
    assert (body["state"], body.get("error_code")) == ("failed", "label_not_releasable")


@pytest.mark.parametrize(
    "reply",
    [
        "not json at all",
        {"caption": "x" * 301, "objects": [], "has_visible_text": False},
        {"caption": "ok", "objects": [], "has_visible_text": False, "run": "run_sql"},
        {"caption": "ok", "objects": ["o"] * 11, "has_visible_text": False},
    ],
)
def test_unusable_model_output_is_refused_not_passed_on(
    live_vision: LiveReal, tokens: Tokens, vision: FakeVision, reply: Any
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    vision.reply = reply
    body = analyze(live_vision, token, upload(live_vision, token, solid(8, 8, (9, 9, 9))))
    assert (body["state"], body.get("error_code")) == ("failed", "unusable_model_output")


def test_text_artifacts_cannot_be_analyzed_as_images(live_vision: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    stored = live_vision.call(
        token,
        "store_artifact",
        {"media_type": "text/plain", "content_base64": base64.b64encode(b"notes").decode()},
    )["structuredContent"]
    reply = live_vision.call(token, "analyze_image", {"artifact_id": stored["artifact_id"]})
    assert reply["structuredContent"]["code"] == "POLICY_DENIED"
