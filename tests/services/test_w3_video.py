"""W3 video generation over HTTP (ADR-0038) with real tokens, PostgreSQL, Cedar, the artifact
store and the managed viewer. ComfyUI is a fake (the same one as the unit tests) and the Wan
files are small stand-ins with their own hashes.

A video job stores an MP4 as the owner's private artifact and returns only its handle; the start
image of image-to-video must be the caller's own PNG at L2 or below; the viewer plays it with
byte ranges, audits the view once and exports it only on an explicit download."""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters import comfyui
from pel_core.adapters.comfyui import MANIFEST, ComfyUIAdapter
from pel_core.adapters.manifests import load_manifest
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.pngtools import solid
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p8_console import audit_count
from tests.services.test_p8_viewer import Person, store
from tests.unit.test_w3_video import MP4, FakeComfy

pytestmark = pytest.mark.services
EMPTY = (
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"  # pragma: allowlist secret
)


@pytest.fixture
def fake() -> FakeComfy:
    return FakeComfy()


@pytest.fixture
def live(real_settings: Settings, tmp_path: Path, fake: FakeComfy) -> Iterator[LiveReal]:
    models = tmp_path / "models"
    (models / "checkpoints").mkdir(parents=True)
    (models / "checkpoints" / "DreamShaper_8_pruned.safetensors").write_bytes(b"")
    pinned = {}
    for folder, (name, _, _) in comfyui.VIDEO_FILES.items():
        (models / folder).mkdir()
        data = f"synthetic {folder}".encode()
        (models / folder / name).write_bytes(data)
        pinned[folder] = (name, len(data), hashlib.sha256(data).hexdigest())
    profile = tmp_path / "comfyui.sh"
    profile.write_text("")
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    monkey = pytest.MonkeyPatch()
    monkey.setattr(comfyui, "VIDEO_FILES", pinned)
    monkey.setattr(comfyui, "CHECKPOINT_BYTES", 0)
    monkey.setattr(comfyui, "CHECKPOINT_SHA256", EMPTY)
    adapter = ComfyUIAdapter(
        transport=httpx2.MockTransport(fake), profile=profile,
        checkpoints=models / "checkpoints", poll=0.0,
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    settings = real_settings.model_copy(update={"enable_viewer": True})
    try:
        yield from serve(build_real_gateway(settings, adapters={"comfyui": adapter}), real_settings)
    finally:
        monkey.undo()


def finish(live: LiveReal, token: str, body: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while body.get("state") not in {"succeeded", "failed", "canceled", "timed_out"}:
        assert time.monotonic() < deadline, body
        time.sleep(0.1)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    if body["state"] == "succeeded":
        body = live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return body


def names(live: LiveReal, token: str) -> set[str]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    return {t["name"] for t in live.post(body, token).json()["result"]["tools"]}


def test_a_video_is_stored_privately_and_only_its_handle_comes_back(
    live: LiveReal, tokens: Tokens, fake: FakeComfy
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    assert {"generate_video", "generate_video_from_image", "list_video_workflows"} <= names(
        live, token
    )
    assert "generate_video" not in names(live, tokens.agent())
    listing = live.call(token, "list_video_workflows", {})["structuredContent"]
    assert listing["licence"] == "Apache-2.0"
    assert listing["max_duration_seconds"] == 5
    started = live.call(token, "generate_video", {
        "prompt": "A synthetic paper boat drifting", "resolution": "480p", "aspect_ratio": "9:16",
        "duration_seconds": 2, "fps": 16, "seed": 7})["structuredContent"]  # fmt: skip
    done = finish(live, token, started)
    assert done["state"] == "succeeded", done
    result = done["result"]
    assert result == {"artifact_id": result["artifact_id"], "width": 480, "height": 832,
                      "frames": 33, "fps": 16, "duration_seconds": 2.06, "seed": 7,
                      "workflow": "txt2video-wan22-5b-v1"}  # fmt: skip
    graph = fake.graphs[-1]
    assert (graph["7"]["inputs"]["width"], graph["7"]["inputs"]["height"]) == (480, 832)
    assert graph["7"]["inputs"]["length"] == 33
    listed = live.call(token, "list_artifacts", {})["structuredContent"]["artifacts"]
    mine = [a for a in listed if a["artifact_id"] == result["artifact_id"]]
    assert mine[0]["media_type"] == "video/mp4"
    assert mine[0]["label"] == "L2"
    assert "mp4_base64" not in str(done)
    refused = live.call(token, "generate_video", {"prompt": "x", "duration_seconds": 30})
    assert refused["isError"] is True


def test_image_to_video_takes_only_the_callers_own_png_at_l2_or_below(
    live: LiveReal, tokens: Tokens, fake: FakeComfy, app_engine: Engine
) -> None:
    analyst = tokens.password("pel-test-runner", "analyst-a")
    employee = tokens.password("pel-test-runner", "employee-a")
    image = store(live, analyst, solid(16, 16, (5, 120, 200)))
    done = finish(live, analyst, live.call(analyst, "generate_video_from_image", {
        "artifact_id": image, "prompt": "the square turns", "resolution": "480p",
        "duration_seconds": 1, "fps": 16})["structuredContent"])  # fmt: skip
    assert done["state"] == "succeeded", done
    assert done["result"]["workflow"] == "img2video-wan22-5b-v1"
    assert fake.uploads  # the start image went to ComfyUI's private input folder
    # someone else's image looks like none
    theirs = live.call(employee, "generate_video_from_image", {"artifact_id": image,
                                                               "prompt": "x"})  # fmt: skip
    assert theirs["isError"] is True
    # a restricted (L3) image never reaches a model
    secret = live.call(analyst, "store_artifact", {
        "media_type": "image/png", "label": "L3",
        "content_base64": base64.b64encode(solid(8, 8, (1, 1, 1))).decode()})["structuredContent"]  # fmt: skip
    blocked = finish(live, analyst, live.call(analyst, "generate_video_from_image", {
        "artifact_id": secret["artifact_id"], "prompt": "x"})["structuredContent"])  # fmt: skip
    assert blocked["state"] == "failed"
    with app_engine.connect() as db:
        code = db.execute(text("SELECT error_code FROM pel.jobs WHERE id = :j"),
                          {"j": blocked["job_id"]}).scalar_one()  # fmt: skip
    assert code == "label_not_allowed"
    note = store(live, analyst, b"Synthetic text, not an image.", "text/plain")
    assert live.call(analyst, "generate_video_from_image", {"artifact_id": note,
                                                            "prompt": "x"})["isError"] is True  # fmt: skip


def test_the_viewer_plays_it_in_ranges_audits_once_and_exports_only_on_request(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    done = finish(live, token, live.call(token, "generate_video", {
        "prompt": "A synthetic lighthouse", "resolution": "480p", "duration_seconds": 1,
        "fps": 16})["structuredContent"])  # fmt: skip
    video = done["result"]["artifact_id"]
    person = Person(live, identities, "analyst-a")
    path = f"/api/artifacts/{video}/content"
    before = audit_count(app_engine, "user-analyst-a", "view_artifact", "allowed")
    whole = person.get(path)
    assert whole.status_code == 200
    assert whole.headers["content-type"] == "video/mp4"
    assert whole.headers["accept-ranges"] == "bytes"
    assert whole.headers["content-disposition"] == "inline"
    assert whole.content == MP4

    def ranged(spec: str) -> httpx2.Response:
        with httpx2.Client(timeout=10) as http:
            return http.get(person.base + path, headers={"Cookie": person.cookie, "Range": spec})

    first = ranged("bytes=0-15")
    assert first.status_code == 206
    assert first.content == MP4[:16]
    assert first.headers["content-range"] == f"bytes 0-15/{len(MP4)}"
    rest = ranged("bytes=16-")
    assert rest.status_code == 206
    assert rest.content == MP4[16:]
    assert ranged(f"bytes={len(MP4)}-").status_code == 416
    assert ranged("bytes=a-b").status_code == 416
    # the whole view and the first range are audited; the follow-up range is not
    assert audit_count(app_engine, "user-analyst-a", "view_artifact", "allowed") == before + 2
    saved = person.get(path + "?download=1")
    assert saved.headers["content-disposition"] == f'attachment; filename="{video}.mp4"'
    stranger = Person(live, identities, "employee-a")
    assert stranger.get(path).status_code == 404
