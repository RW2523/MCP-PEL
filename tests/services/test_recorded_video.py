"""Recorded video over HTTP (ADR-0051): uploads are rebuilt in the confined step, a person sees
only their own videos, the model gets small pictures and never the file, and a part is a private
file with the video's label. Real tokens, PostgreSQL, Cedar, ffmpeg and viewer; a stand-in model
(the real one runs in ``test_recorded_video_device.py``)."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p5_documents import FakeOllama, finish
from tests.services.test_p5_vision import LOCK as VISION_LOCK
from tests.services.test_p8_viewer import Person as Viewer
from tests.services.test_w1_workspace import Person
from tests.unit.test_a1_speech import FakeSpeech
from tests.videotools import HIDDEN, INSTALLED, video

pytestmark = [pytest.mark.services,
              pytest.mark.skipif(not INSTALLED, reason="needs ffmpeg")]  # fmt: skip
SEEN = "A coloured test card with a clock."


class Model(FakeOllama):
    def __init__(self) -> None:
        super().__init__()
        self.answer = SEEN
        self.pictures: list[bytes] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/chat":
            for message in json.loads(request.content)["messages"]:
                self.pictures += [base64.b64decode(p) for p in message.get("images", [])]
        return super().__call__(request)


@pytest.fixture
def model() -> Model:
    return Model()


@pytest.fixture
def speech() -> FakeSpeech:
    return FakeSpeech()


@pytest.fixture
def live(real_settings: Settings, model: Model, speech: FakeSpeech) -> Iterator[LiveReal]:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=VISION_LOCK, transport=httpx2.MockTransport(model), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    settings = real_settings.model_copy(update={
        "enable_viewer": True, "enable_workspace": True, "enable_speech": True})  # fmt: skip
    gateway = build_real_gateway(settings, adapters={"ollama": adapter}, speech=speech)
    yield from serve(gateway, real_settings)


def store(live: LiveReal, token: str, data: bytes, label: str = "L2") -> dict[str, Any]:
    return dict(live.call(token, "store_artifact", {
        "media_type": "video/mp4", "content_base64": base64.b64encode(data).decode(),
        "label": label}))  # fmt: skip


def run(live: LiveReal, token: str, tool: str, **arguments: Any) -> dict[str, Any]:
    body = live.call(token, tool, arguments)
    assert not body.get("isError"), body
    return finish(live, token, body["structuredContent"])


def test_a_video_is_stored_clean_and_looked_at_picture_by_picture(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], tmp_path: Path, model: Model,
    speech: FakeSpeech,
) -> None:  # fmt: skip
    token = tokens.password("pel-test-runner", "analyst-a")
    kept = store(live, token, video(tmp_path))["structuredContent"]["artifact_id"]
    done = run(live, token, "analyze_video", artifact_id=kept, frames=3, question="What is it?")
    assert done["state"] == "succeeded", done
    found = done["result"]
    assert [m["description"] for m in found["moments"]] == [SEEN] * 3
    assert (found["summary"], found["words"]) == (SEEN, "average engineering salary")
    assert (found["width"], found["height"], found["label"]) == (320, 180, "L2")
    assert len(speech.heard) == 1
    assert len(model.pictures) == 3
    assert all(p.startswith(b"\x89PNG") for p in model.pictures)  # drawn here, never the file
    assert any("What is it?" in p for p in model.prompts)
    # The file a person gets back holds neither the name nor the place.
    shown = Viewer(live, identities, "analyst-a").get(f"/api/artifacts/{kept}/content")
    assert shown.headers["content-type"] == "video/mp4"
    assert HIDDEN.encode() not in shown.content


def test_a_part_becomes_a_private_file_with_the_same_label(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], tmp_path: Path, model: Model
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    secret = store(live, token, video(tmp_path), "L3")["structuredContent"]["artifact_id"]
    viewer = Viewer(live, identities, "analyst-a")
    for operation, more, start in (
        ("cut", {"start_ms": 1000, "end_ms": 2500}, b"ftyp"),
        ("picture", {"start_ms": 1000}, b"PNG"),
        ("sound", {}, b"RIFF"),
    ):
        done = run(live, token, "process_video", artifact_id=secret, operation=operation, **more)
        assert done["state"] == "succeeded", done
        assert (done["result"]["operation"], done["result"]["label"]) == (operation, "L3")
        made = viewer.get(f"/api/artifacts/{done['result']['artifact_id']}/content")
        assert start in made.content[:12]
    # The model never sees a restricted video, however it is asked.
    failed = run(live, token, "analyze_video", artifact_id=secret)
    assert (failed["state"], failed["error_code"]) == ("failed", "label_not_releasable")
    assert model.pictures == []


def test_someone_elses_video_looks_like_none(
    live: LiveReal, tokens: Tokens, tmp_path: Path
) -> None:
    owner = tokens.password("pel-test-runner", "analyst-a")
    other = tokens.password("pel-test-runner", "employee-a")
    kept = store(live, owner, video(tmp_path))["structuredContent"]["artifact_id"]
    for tool, more in (("analyze_video", {}), ("process_video", {"operation": "picture"})):
        theirs = live.call(other, tool, {"artifact_id": kept, **more})["structuredContent"]
        none = live.call(other, tool, {"artifact_id": "art-" + "0" * 32, **more})
        assert theirs["code"] == none["structuredContent"]["code"] == "POLICY_DENIED"


def test_bad_uploads_and_bad_times_are_refused(
    live: LiveReal, tokens: Tokens, tmp_path: Path
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    assert store(live, token, b"#EXTM3U\nfile:///etc/passwd\n")["isError"] is True
    kept = store(live, token, video(tmp_path))["structuredContent"]["artifact_id"]
    for wrong in ({"operation": "stream"}, {"operation": "cut", "start_ms": -1},
                  {"operation": "cut", "start_ms": 2000, "end_ms": 1000},
                  {"operation": "cut", "start_ms": 1.5},
                  {"operation": "cut", "filter": "movie=/etc/passwd"}):  # fmt: skip
        refused = live.call(token, "process_video", {"artifact_id": kept, **wrong})
        assert refused["structuredContent"]["code"] == "INVALID_SCHEMA", wrong
    late = run(live, token, "process_video", artifact_id=kept, operation="cut", start_ms=30_000)
    assert (late["state"], late["error_code"]) == ("failed", "video_bad_times")


def test_the_workspace_takes_a_larger_video_and_nothing_else_that_large(
    live: LiveReal, identities: dict[str, Any], tmp_path: Path
) -> None:
    person = Person(live, identities, "analyst-a")
    big = video(tmp_path, size="640x360", seconds=2, sound=False,
                source="nullsrc=size=640x360:rate=24:duration=2,geq=random(1)*255:128:128",
                extra=("-crf", "8"))  # fmt: skip
    assert 6_000_000 < len(big) * 4 // 3 < 22_000_000  # more than MCP takes in one request
    sent = {"media_type": "video/mp4", "content_base64": base64.b64encode(big).decode()}
    assert person.request("POST", "/api/v1/tools/store_artifact", sent).status_code == 200
    text = {"media_type": "text/plain", "content_base64": base64.b64encode(b"a" * 5_000_000)
            .decode()}  # fmt: skip
    assert person.request("POST", "/api/v1/tools/store_artifact", text).status_code == 422
    other = {"artifact_id": "art-" + "0" * 32, "question": "a" * 7_000_000}
    assert person.request("POST", "/api/v1/tools/analyze_video", other).status_code == 413
