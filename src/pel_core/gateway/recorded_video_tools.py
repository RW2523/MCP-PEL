"""Handlers for ``analyze_video`` and ``process_video`` (ADR-0051)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, JsonValue

from pel_core.artifacts import ArtifactStore
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.jobs.recorded_video import ANALYZE_VIDEO, MP4, PROCESS_VIDEO
from pel_core.registry.recorded_video import MAX_FRAMES, MAX_QUESTION_CHARS, MAX_VIDEO_SECONDS
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

Payload = dict[str, JsonValue]
Milliseconds = Annotated[int, Field(ge=0, le=MAX_VIDEO_SECONDS * 1000)]


class AnalyzeRequest(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]
    frames: Annotated[int, Field(ge=1, le=MAX_FRAMES)] = 6
    question: Annotated[str, Field(min_length=1, max_length=MAX_QUESTION_CHARS)] | None = None
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class ProcessRequest(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]
    operation: Literal["cut", "picture", "sound"]
    start_ms: Milliseconds = 0
    end_ms: Milliseconds | None = None
    keep_sound: bool = True
    max_height: Literal[480, 720, 1080] | None = None
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class RecordedVideoTools:
    def __init__(self, jobs: JobTools, artifacts: ArtifactStore) -> None:
        self._jobs = jobs
        self._artifacts = artifacts

    def _own_video(self, ctx: TrustedContext, artifact_id: str) -> None:
        record = self._artifacts.describe(ctx, artifact_id)
        if record is None or record.media_type != MP4:  # someone else's video looks like none
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)

    def analyze_video(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(AnalyzeRequest, arguments, max_bytes=4_000)
        self._own_video(ctx, request.artifact_id)
        wanted = request.model_dump(exclude={"wait_seconds"}, exclude_none=True)
        return self._jobs.submit_job(ctx, ANALYZE_VIDEO, wanted, request.wait_seconds)

    def process_video(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(ProcessRequest, arguments)
        if request.end_ms is not None and request.end_ms <= request.start_ms:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        self._own_video(ctx, request.artifact_id)
        wanted = request.model_dump(exclude={"wait_seconds"}, exclude_none=True)
        return self._jobs.submit_job(ctx, PROCESS_VIDEO, wanted, request.wait_seconds,
                                     side_effect="private_write")  # fmt: skip
