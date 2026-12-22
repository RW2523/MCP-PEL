"""Handlers for live vision sessions (E4, ADR-0024). Frames arrive through the managed viewer,
never through these tools; these start, read, change and stop the person's own sessions."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.jobs.states import JobState
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.vision.live import (
    MAX_FOCUS_CHARS,
    MAX_INTERVAL_SECONDS,
    MAX_MINUTES,
    MIN_INTERVAL_SECONDS,
    VISION_SESSION,
    LiveFrames,
    owner_of,
)

Payload = dict[str, JsonValue]
_JOB = r"^job-[0-9a-f]{32}$"
VIEWER_PATH = "/viewer/#vision"


class StartRequest(Contract):
    focus: Annotated[str, Field(max_length=MAX_FOCUS_CHARS)] = ""
    interval_seconds: Annotated[float, Field(ge=MIN_INTERVAL_SECONDS, le=MAX_INTERVAL_SECONDS)] = (
        2.0
    )
    minutes: Annotated[int, Field(ge=1, le=MAX_MINUTES)] = 5


class SessionRequest(Contract):
    session_id: Annotated[str, Field(pattern=_JOB)]


class ReadRequest(SessionRequest):
    since: Annotated[int, Field(ge=0)] = 0


class UpdateRequest(SessionRequest):
    focus: Annotated[str | None, Field(max_length=MAX_FOCUS_CHARS)] = None
    interval_seconds: Annotated[
        float | None, Field(ge=MIN_INTERVAL_SECONDS, le=MAX_INTERVAL_SECONDS)
    ] = None


def _none() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


class VisionTools:
    def __init__(self, jobs: JobTools, frames: LiveFrames) -> None:
        self._jobs = jobs
        self._frames = frames

    def _session(self, ctx: TrustedContext, session_id: str) -> JobState:
        job = self._jobs.store.get_for_owner(ctx, session_id)
        if job is None or job.capability != VISION_SESSION:
            raise _none()  # someone else's session looks like none
        return job.state

    def start_vision_session(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(StartRequest, arguments)
        payload = self._jobs.submit_job(
            ctx, VISION_SESSION,
            {"focus": request.focus, "interval_ms": round(request.interval_seconds * 1000),
             "minutes": request.minutes},
            0, side_effect="private_write",
        )  # fmt: skip
        return {
            "session_id": payload["job_id"],
            "state": payload["state"],
            "viewer_path": VIEWER_PATH,
        }

    def get_vision_observations(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(ReadRequest, arguments)
        state = self._session(ctx, request.session_id)
        live = self._frames.read(request.session_id, owner_of(ctx), request.since)
        body: Payload = {"session_id": request.session_id, "state": state.value, "observations": []}
        if live is not None:
            body.update(live)
        return body

    def update_vision_session(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(UpdateRequest, arguments)
        self._session(ctx, request.session_id)
        owner = owner_of(ctx)
        if not self._frames.update(
            request.session_id, owner, request.focus, request.interval_seconds
        ):
            raise PelError(ErrorCode.RESOURCE_QUEUED, ReasonCode.STEP_FAILED)  # not running yet
        live = self._frames.read(request.session_id, owner) or {}
        return {
            "session_id": request.session_id,
            "focus": live.get("focus", ""),
            "interval_seconds": live.get("interval_seconds", 2.0),
        }

    def stop_vision_session(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(SessionRequest, arguments)
        self._session(ctx, request.session_id)
        job = self._jobs.store.request_cancel(ctx, request.session_id)
        state = job.state.value if job is not None else JobState.CANCELED.value
        return {"session_id": request.session_id, "state": state}
