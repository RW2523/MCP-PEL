"""W5 live interaction against the real stack (ADR-0044): a person starts, changes and stops their
own live session from the workspace, each step one relayed gateway call; the session reports the
time it has left; frames still come only from the managed viewer; someone else's session looks
like none; and a session keeps running after the browser that started it signs out, so another
browser of the same person can follow and stop it. The vision model is the E4 fake."""

from __future__ import annotations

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
from tests.pngtools import solid
from tests.services.conftest import LiveReal, serve
from tests.services.test_e4_live_vision import REPLY, Camera
from tests.services.test_p5_vision import LOCK, FakeVision
from tests.services.test_w1_workspace import Person

pytestmark = pytest.mark.services
FINISHED = {"succeeded", "failed", "canceled", "timed_out"}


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
    settings = real_settings.model_copy(
        update={"enable_viewer": True, "enable_live_vision": True, "enable_workspace": True}
    )
    yield from serve(build_real_gateway(settings, adapters={"ollama": adapter}), real_settings)


def relay(person: Person, name: str, arguments: dict[str, Any] | None = None) -> httpx2.Response:
    return person.request("POST", f"/api/v1/tools/{name}", arguments or {})


def until(check: Any, timeout: float = 15) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        found = check()
        if found:
            return found
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.1)


def state(person: Person, session: str) -> str:
    return str(relay(person, "get_job_status", {"job_id": session}).json()["state"])


def active(person: Person) -> list[dict[str, Any]]:
    jobs = relay(person, "list_my_jobs", {"state": "active"}).json()["jobs"]
    return [j for j in jobs if j["tool"] == "start_vision_session"]


def test_a_person_starts_changes_and_stops_a_live_session_from_the_workspace(
    live: LiveReal, identities: dict[str, Any], vision: FakeVision
) -> None:
    person = Person(live, identities, "analyst-a")
    assert "live" in person.get("/api/v1/session").json()["sections"]
    started = relay(person, "start_vision_session",
                    {"focus": "Is there a cup?", "interval_seconds": 0.5, "minutes": 2})  # fmt: skip
    assert started.status_code == 200, started.text
    session = started.json()["session_id"]
    assert started.json()["viewer_path"] == "/viewer/#vision"
    try:
        until(lambda: state(person, session) == "running")
        assert [j["job_id"] for j in active(person)] == [session]
        # The time left is counted from when the model is ready, and never more than chosen.
        seen = until(
            lambda: (
                (b := relay(person, "get_vision_observations", {"session_id": session}).json())
                and isinstance(b.get("seconds_left"), int)
                and b
            )
        )
        assert 0 < seen["seconds_left"] <= 120
        # Frames still come only from the person's managed viewer.
        camera = Camera(live, identities, "analyst-a")
        listed = camera.get("/api/vision/sessions").json()["sessions"]
        assert [s["session_id"] for s in listed] == [session]
        assert 0 < listed[0]["seconds_left"] <= 120
        assert camera.push(session, solid(8, 8, (200, 20, 20))) == 202
        observed = until(
            lambda: (
                (b := relay(person, "get_vision_observations", {"session_id": session}).json())
                and b["observations"]
                and b
            )
        )
        assert observed["observations"][0]["caption"] == REPLY["caption"]
        changed = relay(person, "update_vision_session",
                        {"session_id": session, "focus": "Is the door open?"})  # fmt: skip
        assert changed.json()["focus"] == "Is the door open?"
        # Someone else's session looks like none, and they cannot stop it.
        stranger = Person(live, identities, "employee-a")
        for name in ("get_vision_observations", "stop_vision_session", "update_vision_session"):
            assert relay(stranger, name, {"session_id": session}).status_code == 403, name
        assert session not in str(relay(stranger, "list_my_jobs").json())
        assert state(person, session) == "running"
    finally:
        stopped = relay(person, "stop_vision_session", {"session_id": session})
    assert stopped.json()["state"] in {"cancel_requested", "canceled"}
    until(lambda: state(person, session) in FINISHED)
    assert state(person, session) == "canceled"
    assert active(person) == []
    after = relay(person, "get_vision_observations", {"session_id": session}).json()
    assert after["observations"] == []
    assert "seconds_left" not in after  # it ended with the session


def test_a_session_outlives_the_browser_that_started_it_and_another_browser_stops_it(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    phone = Person(live, identities, "analyst-a")
    started = relay(phone, "start_vision_session", {"interval_seconds": 1, "minutes": 1})
    session = started.json()["session_id"]
    mac = Person(live, identities, "analyst-a")
    try:
        until(lambda: state(phone, session) == "running")
        assert phone.request("POST", "/auth/logout", {}).status_code in {200, 204}
        assert relay(phone, "list_my_jobs").status_code == 401  # that browser is signed out
        time.sleep(1.5)
        # The work kept going: the person's other browser sees it running and can end it.
        assert [j["job_id"] for j in active(mac)] == [session]
        assert state(mac, session) == "running"
    finally:
        relay(mac, "stop_vision_session", {"session_id": session})
    until(lambda: state(mac, session) in FINISHED)
    assert state(mac, session) == "canceled"
