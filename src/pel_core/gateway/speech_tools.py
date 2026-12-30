"""Handlers for the speech and voice tools (A1, ADR-0050). Sound for a voice session arrives
through the person's own workspace page, never through these tools."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, JsonValue

from pel_core.artifacts import ArtifactStore
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.jobs.speech import GENERATE_AUDIO, TRANSCRIBE_AUDIO
from pel_core.jobs.states import JobState
from pel_core.media import WAV
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.speech.live import MAX_MINUTES, VOICE_SESSION

Payload = dict[str, JsonValue]
Voice = Literal["us_heart", "us_michael", "gb_emma", "gb_george"]
WORKSPACE_PATH = "/workspace/#/chat"


class TranscribeRequest(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class SpeakRequest(Contract):
    text: Annotated[str, Field(min_length=1, max_length=2000)]
    voice: Voice = "us_heart"
    speed_percent: Annotated[int, Field(ge=70, le=130)] = 100
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class StartRequest(Contract):
    minutes: Annotated[int, Field(ge=1, le=MAX_MINUTES)] = 5
    voice: Voice = "us_heart"


class SessionRequest(Contract):
    session_id: Annotated[str, Field(pattern=r"^job-[0-9a-f]{32}$")]


def _none() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


class SpeechTools:
    def __init__(self, jobs: JobTools, artifacts: ArtifactStore) -> None:
        self._jobs = jobs
        self._artifacts = artifacts

    def transcribe_audio(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(TranscribeRequest, arguments)
        record = self._artifacts.describe(ctx, request.artifact_id)
        if record is None or record.media_type != WAV:
            raise _none()  # someone else's recording looks like none
        return self._jobs.submit_job(
            ctx, TRANSCRIBE_AUDIO, {"artifact_id": request.artifact_id}, request.wait_seconds
        )

    def generate_audio(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(SpeakRequest, arguments, max_bytes=14_000)
        return self._jobs.submit_job(
            ctx, GENERATE_AUDIO,
            {"text": request.text, "voice": request.voice, "speed_percent": request.speed_percent},
            request.wait_seconds, side_effect="private_write",
        )  # fmt: skip

    def start_voice_session(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(StartRequest, arguments)
        payload = self._jobs.submit_job(
            ctx, VOICE_SESSION, {"minutes": request.minutes, "voice": request.voice}, 0,
            side_effect="private_write",
        )  # fmt: skip
        return {"session_id": payload["job_id"], "state": payload["state"],
                "workspace_path": WORKSPACE_PATH}  # fmt: skip

    def stop_voice_session(self, ctx: TrustedContext, arguments: Any) -> Payload:
        session_id = parse_arguments(SessionRequest, arguments).session_id
        job = self._jobs.store.get_for_owner(ctx, session_id)
        if job is None or job.capability != VOICE_SESSION:
            raise _none()  # someone else's session looks like none
        stopped = self._jobs.store.request_cancel(ctx, session_id)
        state = stopped.state.value if stopped is not None else JobState.CANCELED.value
        return {"session_id": session_id, "state": state}
