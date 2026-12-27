"""E4 live vision over HTTP (ADR-0024): real tokens, Cedar, the job system and the managed viewer;
Ollama is the P5 fake (it records every image it is sent).

A session is started over MCP; the person's viewer session posts frames; observations come back
over MCP and in the viewer; nothing about a frame is stored; revocation and stop end a session;
the vision pool runs one session at a time.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.cli import revoke_grant
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from pel_core.web.session import CSRF_HEADER
from tests.pngtools import solid
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_p5_vision import LOCK, FakeVision
from tests.services.test_p8_console import tokens_for

pytestmark = pytest.mark.services
REPLY = {"caption": "A red square on a desk.", "objects": ["square"],
         "has_visible_text": False, "answer": "No cup is visible."}  # fmt: skip


@pytest.fixture
def vision() -> FakeVision:
    fake = FakeVision()
    fake.reply = REPLY
    return fake


@pytest.fixture
def live(real_settings: Settings, vision: FakeVision) -> Iterator[LiveReal]:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(vision), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    settings = real_settings.model_copy(update={"enable_viewer": True, "enable_live_vision": True})
    yield from serve(build_real_gateway(settings, adapters={"ollama": adapter}), real_settings)


class Camera:
    """A person's browser in the managed viewer, posting frames like the camera page does."""

    def __init__(self, live: LiveReal, identities: dict[str, Any], user: str) -> None:
        assert live.gateway.viewer is not None
        self.session = live.gateway.viewer.sessions.open_session(
            tokens_for(identities, user, "pel-viewer-test")
        )
        assert self.session is not None
        root = live.url.rsplit("/mcp", 1)[0]
        self.base, self.origin = root + "/viewer", root

    def headers(self) -> dict[str, str]:
        assert self.session is not None
        return {"Cookie": f"pel_viewer_session={self.session.id}",
                CSRF_HEADER: self.session.csrf, "Origin": self.origin}  # fmt: skip

    def push(self, session_id: str, frame: bytes, content_type: str = "image/png") -> int:
        with httpx2.Client(timeout=10) as http:
            return http.post(f"{self.base}/api/vision/sessions/{session_id}/frames",
                             content=frame, headers={**self.headers(),
                                                     "Content-Type": content_type}).status_code  # fmt: skip

    def get(self, path: str) -> httpx2.Response:
        with httpx2.Client(timeout=10) as http:
            return http.get(self.base + path, headers=self.headers())


def start(live: LiveReal, token: str, **arguments: Any) -> str:
    out = live.call(token, "start_vision_session", {"interval_seconds": 0.5, **arguments})
    assert out.get("isError") is not True, out
    assert out["structuredContent"]["viewer_path"] == "/viewer/#vision"
    return str(out["structuredContent"]["session_id"])


def wait_running(live: LiveReal, token: str, session: str) -> None:
    deadline = time.monotonic() + 15
    while True:
        state = live.call(token, "get_job_status", {"job_id": session})["structuredContent"]
        if state["state"] == "running":
            return
        assert time.monotonic() < deadline, state
        time.sleep(0.1)


def observations(live: LiveReal, token: str, session: str, count: int) -> dict[str, Any]:
    deadline = time.monotonic() + 15
    while True:
        body = live.call(token, "get_vision_observations", {"session_id": session})
        seen = body["structuredContent"]
        if len(seen.get("observations", [])) >= count:
            return dict(seen)
        assert time.monotonic() < deadline, seen
        time.sleep(0.1)


def settle(live: LiveReal, token: str, session: str, timeout: float = 15) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        body = live.call(token, "get_job_status", {"job_id": session})["structuredContent"]
        if body["state"] in {"succeeded", "failed", "canceled", "timed_out"}:
            return dict(body)
        assert time.monotonic() < deadline, body
        time.sleep(0.1)


def test_frames_from_the_viewer_become_observations_and_are_never_stored(
    live: LiveReal,
    tokens: Tokens,
    identities: dict[str, Any],
    vision: FakeVision,
    app_engine: Engine,
    real_settings: Settings,
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    session = start(live, token, focus="Is there a cup?")
    wait_running(live, token, session)
    camera = Camera(live, identities, "analyst-a")
    listed = camera.get("/api/vision/sessions").json()["sessions"]
    mine = [s for s in listed if s["session_id"] == session]
    assert mine == [{"session_id": session, "focus": "Is there a cup?", "interval_seconds": 0.5,
                     "seconds_left": mine[0]["seconds_left"]}]  # fmt: skip
    assert isinstance(mine[0]["seconds_left"], int)
    assert 0 < mine[0]["seconds_left"] <= 300
    marker = b"PELFRAMECANARY"
    frames = [solid(8, 8, (200, 20, 20)) + marker, solid(8, 8, (20, 200, 20)) + marker]
    for frame in frames:
        assert camera.push(session, frame) == 202
        time.sleep(0.6)
    seen = observations(live, token, session, 2)
    assert seen["frames_received"] == 2
    assert seen["observations"][0]["caption"] == "A red square on a desk."
    assert seen["observations"][0]["answer"] == "No cup is visible."
    assert vision.images == frames  # the model saw each frame once
    shown = camera.get(f"/api/vision/sessions/{session}/observations?since=1").json()
    assert [o["seq"] for o in shown["observations"]] == [2]
    assert live.call(token, "stop_vision_session", {"session_id": session})["structuredContent"][
        "state"
    ] in {"cancel_requested", "canceled"}
    assert settle(live, token, session)["state"] == "canceled"
    # Nothing about a frame was kept: not in the database, the artifact folder or the result.
    with app_engine.connect() as db:
        for table, column in (("jobs", "request::text"), ("jobs", "result::text"),
                              ("audit_events", "body_canonical")):  # fmt: skip
            hits = db.execute(
                text(f"SELECT count(*) FROM pel.{table} WHERE {column} LIKE :m"),  # noqa: S608
                {"m": "%PELFRAMECANARY%"},
            ).scalar_one()
            assert hits == 0, table
    for path in real_settings.artifact_dir.iterdir():
        assert marker not in path.read_bytes()
    after = live.call(token, "get_vision_observations", {"session_id": session})
    assert after["structuredContent"]["observations"] == []  # observations ended with it


def test_frames_are_refused_unless_they_are_the_owners_and_well_formed(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], vision: FakeVision
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    session = start(live, token)
    wait_running(live, token, session)
    mine, other = Camera(live, identities, "analyst-a"), Camera(live, identities, "employee-a")
    assert other.push(session, solid(4, 4, (1, 2, 3))) == 404  # someone else's: looks like none
    assert mine.push(session, b"GIF89a......") == 415
    assert mine.push(session, b"\xff\xd8\xff" + b"x" * (1024 * 1024 + 1)) == 413
    with httpx2.Client(timeout=10) as http:  # no CSRF token or origin: refused before anything
        bare = http.post(f"{mine.base}/api/vision/sessions/{session}/frames",
                         content=solid(4, 4, (1, 2, 3)),
                         headers={"Cookie": mine.headers()["Cookie"]})  # fmt: skip
    assert bare.status_code == 403
    assert mine.push(session, solid(4, 4, (9, 9, 9))) == 202
    assert mine.push(session, solid(4, 4, (9, 9, 8))) == 429  # under 0.5 s apart
    assert other.get(f"/api/vision/sessions/{session}/observations").status_code == 404
    hr = tokens.password("pel-test-runner", "hr-admin-a")
    refused = live.call(hr, "get_vision_observations", {"session_id": session})
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    live.call(token, "stop_vision_session", {"session_id": session})
    settle(live, token, session)


def test_revoking_the_grant_ends_a_live_session_within_seconds(
    live: LiveReal,
    tokens: Tokens,
    identities: dict[str, Any],
    migrator: Engine,
    app_engine: Engine,
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    session = start(live, token)
    wait_running(live, token, session)
    revoke_grant(migrator, grant)
    revoked = time.monotonic()
    ended = settle(live, token, session, timeout=10)
    assert ended["state"] == "failed"
    with app_engine.connect() as db:
        code = db.execute(text("SELECT error_code FROM pel.jobs WHERE id = :j"),
                          {"j": session}).scalar_one()  # fmt: skip
    assert code == "not_authorized"
    assert time.monotonic() - revoked < 7  # within the 5 s re-check, plus a poll
    camera = Camera(live, identities, "analyst-a")
    assert camera.push(session, solid(4, 4, (5, 5, 5))) == 404


def test_one_session_holds_the_gpu_at_a_time(live: LiveReal, tokens: Tokens) -> None:
    analyst = tokens.password("pel-test-runner", "analyst-a")
    employee = tokens.password("pel-test-runner", "employee-a")
    first = start(live, analyst)
    wait_running(live, analyst, first)
    second = start(live, employee)
    time.sleep(1.5)
    queued = live.call(employee, "get_job_status", {"job_id": second})["structuredContent"]
    assert queued["state"] == "queued"  # the vision pool's one slot is taken
    live.call(analyst, "stop_vision_session", {"session_id": first})
    settle(live, analyst, first)
    wait_running(live, employee, second)
    live.call(employee, "stop_vision_session", {"session_id": second})
    settle(live, employee, second)


def test_live_vision_is_off_unless_switched_on(live_real: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    listing = live_real.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token).json()
    assert "start_vision_session" not in {t["name"] for t in listing["result"]["tools"]}
