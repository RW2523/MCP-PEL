"""W5 live interaction (ADR-0044): a live session reports the time it has left, counted from when
the model is ready; the workspace relays only the session tools (frames still come only from the
managed viewer); and the notification preference is off by default."""

from __future__ import annotations

from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from tests.unit.test_e4_live_vision import (
    JPEG,
    ME,
    OTHER,
    Clock,
    Lifecycle,
    Owners,
    session_job,
)
from tests.unit.test_workflow_engine import GRANT

from pel_core.registry.live_vision import GET_VISION_OBSERVATIONS
from pel_core.vision.live import LiveFrames, VisionSession
from pel_core.workspace.app import WORKSPACE_TOOLS
from pel_core.workspace.preferences import Preferences


def test_time_left_starts_with_the_clock_counts_down_and_never_goes_below_zero() -> None:
    clock = Clock()
    frames = LiveFrames(monotonic=clock)
    frames.open("s1", ME, "", 2.0)
    assert frames.sessions(ME)[0]["seconds_left"] is None  # the model is still loading
    assert frames.read("s1", ME)["seconds_left"] is None  # type: ignore[index]
    clock.now = 100.0
    frames.start_clock("s1", 300)
    clock.now = 160.4
    assert frames.sessions(ME)[0]["seconds_left"] == 240
    assert frames.read("s1", ME)["seconds_left"] == 240  # type: ignore[index]
    clock.now = 999.0
    assert frames.sessions(ME)[0]["seconds_left"] == 0
    assert frames.sessions(OTHER) == []  # someone else's clock is not shown
    frames.start_clock("missing", 60)  # a closed or unknown session: nothing happens


def test_a_session_starts_its_lifetime_after_the_model_is_loaded() -> None:
    clock = Clock()
    frames = LiveFrames(monotonic=clock)
    job = session_job(minutes=2)
    seen: list[Any] = []

    class SlowWarm(Lifecycle):
        def adapter(self, app_id: str) -> Any:
            inner = super().adapter(app_id)

            def execute(operation: str, parameters: dict[str, Any], *a: Any, **k: Any) -> Any:
                if not any("images" in m for m in parameters["messages"]):
                    seen.append(("loading", frames.sessions(ME)[0]["seconds_left"]))
                    clock.now += 90.0  # a cold model load
                return inner.execute(operation, parameters, *a, **k)

            return type(inner)(execute=execute)

    def sleep(seconds: float) -> None:
        if len(seen) == 1:
            seen.append(("ready", frames.sessions(ME)[0]["seconds_left"]))
            frames.push(job.id, ME, JPEG)
        clock.now += 30.0

    handler = VisionSession(
        SlowWarm(),  # type: ignore[arg-type]
        Owners(),
        frames,
        monotonic=clock,
        sleep=sleep,
    )
    result = handler(job, lambda: False, GRANT)
    assert seen == [("loading", None), ("ready", 120)]  # the load did not eat the two minutes
    assert result["ended"] == "time_limit"


def test_the_observation_tool_reports_seconds_left_or_null() -> None:
    assert GET_VISION_OBSERVATIONS.version == "0.2.0"
    checker = Draft202012Validator(dict(GET_VISION_OBSERVATIONS.output_schema))
    base = {"session_id": "job-" + "1" * 32, "state": "running", "observations": []}
    for left in (None, 0, 300, 600):
        assert checker.is_valid({**base, "seconds_left": left})
    for bad in (-1, 601, "5:00", 1.5):
        assert not checker.is_valid({**base, "seconds_left": bad})


def test_the_workspace_relays_the_session_tools_but_never_frames() -> None:
    assert {
        "start_vision_session",
        "get_vision_observations",
        "update_vision_session",
        "stop_vision_session",
    } <= WORKSPACE_TOOLS
    assert not {t for t in WORKSPACE_TOOLS if "frame" in t or "camera" in t}


def test_notifications_are_off_until_the_person_turns_them_on() -> None:
    assert Preferences().notify_finished is False
    assert Preferences.model_validate({"notify_finished": True}).notify_finished is True
    with pytest.raises(ValidationError):
        Preferences.model_validate({"notify_finished": True, "notify_text": "everything"})


def _code(path: Any) -> str:
    import re

    return re.sub(r"^\s*//.*$", "", path.read_text(), flags=re.MULTILINE)  # not comments


def test_the_workspace_opens_no_camera_one_microphone_and_never_uses_web_push() -> None:
    from tests.unit.test_w1_workspace import REPO

    for path in (REPO / "console" / "src" / "workspace").glob("*.ts*"):
        code = _code(path)
        if path.name == "sound.ts":  # A1 (ADR-0050): the one place that opens the microphone
            assert code.count("navigator.mediaDevices.getUserMedia(") == 1
            assert "video: false" in code
            code = code.replace("navigator.mediaDevices.getUserMedia(", "")
        for banned in ("getUserMedia", "mediaDevices", "pushManager", "PushManager",
                       "getDisplayMedia", "audio: true"):  # fmt: skip
            assert banned not in code, (path.name, banned)
    voice = _code(REPO / "console" / "src" / "workspace" / "voice.tsx")
    assert '"visibilitychange"' in voice  # the microphone goes off when the page is hidden
    viewer = _code(REPO / "console" / "src" / "viewer.tsx")
    assert viewer.count("getUserMedia(") == 1
    assert "audio: false" in viewer
    assert "audio: true" not in viewer
    assert '"visibilitychange"' in viewer  # the camera goes off when the page is hidden


def test_a_notification_only_ever_carries_the_fixed_text() -> None:
    import re

    from tests.unit.test_w1_workspace import REPO

    shell = _code(REPO / "console" / "src" / "workspace" / "main.tsx")
    assert 'const FINISHED_NOTICE = "A job finished. Open the workspace to see it.";' in shell
    assert re.findall(r"new Notification\(([^)]*)\)", shell) == ['"MCP-PEL", options']
    assert re.findall(r"showNotification\(([^)]*)\)", shell) == ['"MCP-PEL", options']
    assert 'const options = { body: FINISHED_NOTICE, tag: "pel-job-finished" };' in shell
    assert shell.count("Notification.requestPermission(") == 1  # from the person's click only
    others = [p for p in (REPO / "console" / "src").rglob("*.ts*") if p.name != "main.tsx"]
    for path in others:
        assert "Notification(" not in _code(path), path.name
