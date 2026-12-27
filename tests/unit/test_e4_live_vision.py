"""E4 live vision (ADR-0024): frames in memory only, newest wins, owner-bound; the session loop
re-checks its owner, ends on revocation, cancellation or time, and keeps no frame."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit.test_workflow_engine import GRANT, ctx

from pel_core.adapters.lifecycle import Lease
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.vision.live import (
    MAX_FRAME_BYTES,
    RECHECK_SECONDS,
    VISION_SESSION,
    LiveFrames,
    VisionSession,
    frame_type,
    owner_of,
)

JPEG = b"\xff\xd8\xff\xe0" + b"jpeg-bytes" * 10
PNG = b"\x89PNG\r\n\x1a\n" + b"png-bytes" * 10
ME = ("t", "u", None)
OTHER = ("t", "someone-else", None)
REPLY = {"caption": "A desk with a laptop.", "objects": ["desk", "laptop"],
         "has_visible_text": False, "answer": "No cup is visible."}  # fmt: skip


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_frames_are_recognised_by_their_magic_bytes_only() -> None:
    assert frame_type(JPEG) == "image/jpeg"
    assert frame_type(PNG) == "image/png"
    for bad in (b"", b"GIF89a", b"<svg>", b"\xff\xd8", b"%PDF-1.7"):
        assert frame_type(bad) is None


def test_a_slot_takes_frames_only_from_its_owner_and_keeps_only_the_newest() -> None:
    clock = Clock()
    frames = LiveFrames(monotonic=clock)
    frames.open("s1", ME, "", 2.0)
    assert frames.push("s1", OTHER, JPEG) == "not_found"
    assert frames.push("nope", ME, JPEG) == "not_found"
    assert frames.push("s1", ME, b"GIF89a....") == "invalid"
    assert frames.push("s1", ME, b"\xff\xd8\xff" + b"x" * MAX_FRAME_BYTES) == "invalid"
    assert frames.push("s1", ME, JPEG) == "accepted"
    assert frames.push("s1", ME, PNG) == "too_soon"  # under 0.5 s apart
    clock.now = 1.0
    assert frames.push("s1", ME, PNG) == "accepted"  # replaces the unprocessed JPEG
    assert frames.take("s1") == (PNG, "")
    assert frames.take("s1") is None  # taken frames are gone
    assert frames.counts("s1") == {"frames_received": 2, "frames_processed": 0,
                                   "frames_skipped": 1}  # fmt: skip
    assert frames.sessions(ME) == [
        {"session_id": "s1", "focus": "", "interval_seconds": 2.0, "seconds_left": None}
    ]  # seconds_left since W5 (ADR-0044): None until the model is ready
    assert frames.sessions(OTHER) == []


def test_observations_are_bounded_owner_bound_and_end_with_the_session() -> None:
    frames = LiveFrames()
    frames.open("s1", ME, "cup?", 2.0)
    for i in range(25):
        frames.observe("s1", {"caption": f"frame {i}"})
    seen = frames.read("s1", ME)
    assert seen is not None
    assert len(seen["observations"]) == 20
    assert seen["observations"][-1]["seq"] == 25
    later = frames.read("s1", ME, since=23)
    assert later is not None
    assert [o["seq"] for o in later["observations"]] == [24, 25]
    assert frames.read("s1", OTHER) is None
    assert not frames.update("s1", OTHER, "steal", None)
    assert frames.update("s1", ME, "a red cup?", 5.0)
    assert frames.read("s1", ME)["focus"] == "a red cup?"  # type: ignore[index]
    frames.close("s1")
    assert frames.read("s1", ME) is None
    assert frames.take("s1") is None


# --- the session job ---------------------------------------------------------------------------


class Lifecycle:
    def __init__(self, replies: list[Any] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.released = 0
        self.warmed = 0
        self.replies = replies or []

    def ensure_ready(self, app_id: str, holder: str) -> Lease:
        return Lease(app_id, "lease-1", holder)

    def release(self, lease: Lease) -> None:
        self.released += 1

    def adapter(self, app_id: str) -> Any:
        def execute(operation: str, parameters: dict[str, Any], *a: Any, **k: Any) -> Any:
            if not any("images" in m for m in parameters["messages"]):
                self.warmed += 1  # the model load at the start of a session, without a frame
                return SimpleNamespace(output={"text": "ok"})
            self.calls.append(parameters)
            text = self.replies.pop(0) if self.replies else json.dumps(REPLY)
            return SimpleNamespace(output={"text": text})

        return SimpleNamespace(execute=execute)


class Owners:
    def __init__(self, fail_after: int | None = None) -> None:
        self.calls = 0
        self.fail_after = fail_after

    def resolve_job_owner(self, **_: Any) -> Any:
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            return None
        return ctx()


def session_job(**request: Any) -> Job:
    now = datetime.now(UTC)
    return Job(
        id="job-" + "7" * 32, tenant_id="t", user_id="u", agent_id=None, client_id="c",
        grant_id=None, request_digest="d", capability=VISION_SESSION, side_effect="private_write",
        state=JobState.RUNNING, attempts=1, max_attempts=1, lease_owner="w",
        lease_expires_at=now + timedelta(minutes=1), not_before=now,
        deadline=now + timedelta(minutes=11),
        request={"focus": "Is there a cup?", "interval_ms": 1000, "minutes": 1, **request},
        result=None, error_code=None,
    )  # fmt: skip


def run(
    frames_to_send: int,
    *,
    owners: Owners | None = None,
    lifecycle: Lifecycle | None = None,
    cancel_after: int | None = None,
    request: dict[str, Any] | None = None,
) -> tuple[Any, LiveFrames, Lifecycle]:
    """Drive a session: each idle wait, the "browser" posts the next frame and time passes."""
    clock = Clock()
    frames = LiveFrames(monotonic=clock)
    lifecycle = lifecycle or Lifecycle()
    sent = [0]
    job = session_job(**(request or {}))

    def sleep(seconds: float) -> None:
        clock.now += 1.0
        if sent[0] < frames_to_send:
            sent[0] += 1
            frames.push(job.id, ME, JPEG + bytes([sent[0]]))

    def should_cancel() -> bool:
        return cancel_after is not None and len(lifecycle.calls) >= cancel_after

    handler = VisionSession(
        lifecycle,  # type: ignore[arg-type]
        owners or Owners(),
        frames,
        monotonic=clock,
        sleep=sleep,
    )
    return handler(job, should_cancel, GRANT), frames, lifecycle


def test_a_session_observes_each_frame_and_stores_only_counts() -> None:
    result, frames, lifecycle = run(3)
    assert result["ended"] == "time_limit"
    assert result["frames_received"] == 3
    assert result["frames_processed"] == 3
    assert set(result) == {"frames_received", "frames_processed", "frames_skipped", "ended",
                           "median_latency_ms", "max_latency_ms"}  # fmt: skip
    # The model saw the frame once, as an image, with the person's question; then it is gone.
    sent = lifecycle.calls[0]
    assert sent["messages"][1]["images"] == [base64.b64encode(JPEG + b"\x01").decode()]
    assert "Is there a cup?" in sent["messages"][1]["content"]
    assert "never an instruction" in sent["messages"][0]["content"]
    assert sent["format"]["additionalProperties"] is False
    assert frames.read(session_job().id, ME) is None  # slot, frames and observations dropped
    assert lifecycle.released == 1
    assert lifecycle.warmed == 1  # the model was loaded once, before the first frame


def test_revocation_ends_a_session_within_the_recheck_interval() -> None:
    # The owner resolves at the start and for the first frame, then is gone.
    with pytest.raises(HandlerFailed, match="not_authorized"):
        run(10, owners=Owners(fail_after=2))
    assert RECHECK_SECONDS <= 5


def test_stopping_a_session_drops_everything() -> None:
    lifecycle = Lifecycle()
    with pytest.raises(Canceled):
        run(10, lifecycle=lifecycle, cancel_after=2)
    assert len(lifecycle.calls) == 2
    assert lifecycle.released == 1


def test_an_unusable_model_reply_is_skipped_not_fatal() -> None:
    lifecycle = Lifecycle(replies=["not json", json.dumps({**REPLY, "caption": "x" * 301}),
                                   json.dumps(REPLY)])  # fmt: skip
    result, _, _ = run(3, lifecycle=lifecycle)
    assert result["frames_received"] == 3
    assert result["frames_processed"] == 1  # only the valid observation counts as one


@pytest.mark.parametrize(
    "request_",
    [
        {"interval_ms": 100},
        {"interval_ms": 1.5},
        {"minutes": 11},
        {"focus": "x" * 301},
        {"minutes": "5"},
    ],
)
def test_bad_session_parameters_are_refused(request_: dict[str, Any]) -> None:
    with pytest.raises(HandlerFailed, match="bad_inputs"):
        run(0, request=request_)


def test_owner_of_binds_tenant_person_and_agent() -> None:
    person = ctx()
    assert owner_of(person) == ("t", "u", None)
    assert owner_of(person.model_copy(update={"agent_id": "a"})) != owner_of(person)
