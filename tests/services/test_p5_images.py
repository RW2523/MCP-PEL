"""P5.4: generate_image over HTTP with real tokens and the artifact store; ComfyUI is a fake."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters.comfyui import MANIFEST, ComfyUIAdapter
from pel_core.adapters.manifests import load_manifest
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.pngtools import chunk, solid
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p3_artifacts import who

pytestmark = pytest.mark.services


class FakeComfy:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/system_stats":
            return httpx2.Response(200, json={})
        if path == "/models/checkpoints":
            return httpx2.Response(200, json=["DreamShaper_8_pruned.safetensors"])
        if path == "/prompt":
            self.prompts.append(json.loads(request.content)["prompt"]["6"]["inputs"]["text"])
            return httpx2.Response(200, json={"prompt_id": "p-1"})
        if path.startswith("/history/"):
            image = {"filename": "pel_00001_.png", "subfolder": "", "type": "output"}
            return httpx2.Response(
                200,
                json={
                    "p-1": {
                        "status": {"status_str": "success"},
                        "outputs": {"9": {"images": [image]}},
                    }
                },
            )
        if path == "/view":
            png = solid(16, 16, (5, 6, 7))
            return httpx2.Response(
                200, content=png[:-12] + chunk(b"tEXt", b"prompt\x00secret") + png[-12:]
            )
        return httpx2.Response(404)


@pytest.fixture
def live_images(real_settings: Settings, tmp_path: Path) -> Iterator[LiveReal]:
    profile = tmp_path / "comfyui.sh"
    profile.write_text("")
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    (checkpoints / "DreamShaper_8_pruned.safetensors").write_bytes(b"")
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = ComfyUIAdapter(
        transport=httpx2.MockTransport(FakeComfy()),
        profile=profile,
        checkpoints=checkpoints,
        manifest=manifest.model_copy(update={"resources": small}),
        poll=0.0,
    )
    monkey = pytest.MonkeyPatch()
    monkey.setattr("pel_core.adapters.comfyui.CHECKPOINT_BYTES", 0)
    # The checkpoint is checked by SHA-256 too (R21): this stand-in is the empty file's digest.
    monkey.setattr(
        "pel_core.adapters.comfyui.CHECKPOINT_SHA256",
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",  # pragma: allowlist secret
    )
    try:
        yield from serve(
            build_real_gateway(real_settings, adapters={"comfyui": adapter}), real_settings
        )
    finally:
        monkey.undo()


def generate(live: LiveReal, token: str, **arguments: Any) -> dict[str, Any]:
    body = live.call(token, "generate_image", {"prompt": "a lighthouse", **arguments})
    body = body["structuredContent"]
    deadline = time.monotonic() + 20
    while body.get("state") not in {"succeeded", "failed"}:
        assert "code" not in body, body
        assert time.monotonic() < deadline
        time.sleep(0.1)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    if body["state"] == "succeeded" and "result" not in body:
        body = live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return dict(body)


def test_a_generated_image_is_a_private_artifact_without_metadata(
    live_images: LiveReal, tokens: Tokens
) -> None:
    owner = tokens.password("pel-test-runner", "analyst-a")
    body = generate(live_images, owner, seed=3)
    assert body["state"] == "succeeded", body
    result = body["result"]
    assert set(result) == {"artifact_id", "width", "height", "seed"}
    assert "png" not in json.dumps(body).lower().replace("image/png", "")  # no bytes in MCP
    assert live_images.gateway.artifacts is not None
    stored = live_images.gateway.artifacts.read(who(), result["artifact_id"])
    assert stored is not None
    assert b"tEXt" not in stored
    assert b"secret" not in stored
    other = tokens.password("pel-test-runner", "employee-a")
    listed = live_images.call(other, "list_artifacts", {})["structuredContent"]["artifacts"]
    assert result["artifact_id"] not in {a["artifact_id"] for a in listed}


@pytest.mark.parametrize(
    "arguments",
    [
        {"graph": {"1": {"class_type": "LoadImage"}}},
        {"width": 1024},
        {"ckpt_name": "x.safetensors"},
        {"filename_prefix": "../../etc/x"},
    ],
)
def test_graphs_files_and_out_of_range_values_are_refused(
    live_images: LiveReal, tokens: Tokens, arguments: dict[str, Any]
) -> None:
    owner = tokens.password("pel-test-runner", "analyst-a")
    reply = live_images.call(owner, "generate_image", {"prompt": "p", **arguments})
    assert reply["structuredContent"]["code"] == "INVALID_SCHEMA"


def test_not_offered_to_agents(live_images: LiveReal, tokens: Tokens) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    names = {t["name"] for t in live_images.post(body, tokens.agent()).json()["result"]["tools"]}
    assert "generate_image" not in names
