"""Handlers for the job capabilities. Called by GatewayService after identity and the policy
check for the tool, so each call is reauthorized from scratch.

Ownership is the second check: a job that belongs to someone else (another user, tenant or
agent) is answered exactly like a job id that does not exist.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.jobs import Job, JobConflict, JobState, PostgresJobStore
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

MOCK_CAPABILITY = "mock_long_task"
TEXT_CAPABILITY = "generate_text"
JOB_POLICY_NAMES = {MOCK_CAPABILITY: "submit_mock_task", TEXT_CAPABILITY: "generate_text"}
"""Which public capability's policy governs each internal job capability (for grants)."""
Payload = dict[str, JsonValue]
_SAFE_CODE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")

_UNFINISHED_RESULT = {
    JobState.QUEUED: ErrorCode.RESOURCE_QUEUED,
    JobState.RUNNING: ErrorCode.RESOURCE_QUEUED,
    JobState.RETRY_WAIT: ErrorCode.RESOURCE_QUEUED,
    JobState.CANCEL_REQUESTED: ErrorCode.RESOURCE_QUEUED,
    JobState.CANCELED: ErrorCode.CANCELED,
    JobState.TIMED_OUT: ErrorCode.TIMEOUT,
    JobState.FAILED: ErrorCode.INTERNAL_ERROR,
}


class MockTaskRequest(Contract):
    duration_ms: Annotated[int, Field(ge=1, le=60_000)]
    value: Annotated[int, Field(ge=0, le=1_000_000)]
    idempotency_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")] | None = None


GENERATE_TEXT_ARGUMENT_BYTES = 100_000
"""16,000 characters escaped at up to 6 bytes each, plus the other fields."""


class GenerateTextRequest(Contract):
    prompt: Annotated[str, Field(min_length=1, max_length=16_000)]
    max_tokens: Annotated[int, Field(ge=1, le=2048)] = 512
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 15
    idempotency_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")] | None = None


class JobRef(Contract):
    job_id: Annotated[str, Field(pattern=r"^job-[0-9a-f]{32}$")]


def _status(job: Job) -> Payload:
    return {"job_id": job.id, "state": job.state.value, "attempts": job.attempts}


def _public_result(job: Job) -> Payload:
    """Only the declared fields of a finished job's result, re-typed. Never the request."""
    result = job.result or {}
    if job.capability == TEXT_CAPABILITY:
        return {
            "text": str(result["text"]),
            "model": str(result["model"]),
            "completion_tokens": int(result["completion_tokens"]),
        }
    return {"value": int(result["value"])}


def _not_yours() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


class JobTools:
    def __init__(
        self,
        store: PostgresJobStore,
        *,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        poll_seconds: float = 0.25,
    ) -> None:
        self.store = store
        self._sleep = sleep
        self._monotonic = monotonic
        self._poll = poll_seconds

    def generate_text(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue a generation job, then wait briefly for it. The model is fixed server-side."""
        request = parse_arguments(
            GenerateTextRequest, arguments, max_bytes=GENERATE_TEXT_ARGUMENT_BYTES
        )
        try:
            job = self.store.submit(
                ctx,
                TEXT_CAPABILITY,
                {"prompt": request.prompt, "max_tokens": request.max_tokens},
                side_effect="none",
                idempotency_key=request.idempotency_key,
                timeout=timedelta(minutes=10),
                max_attempts=2,
            )
        except JobConflict:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT) from None
        deadline = self._monotonic() + request.wait_seconds
        while not job.terminal and self._monotonic() < deadline:
            self._sleep(self._poll)
            latest = self.store.get_for_owner(ctx, job.id)
            if latest is None:
                raise _not_yours()
            job = latest
        payload = _status(job)
        if job.state is JobState.SUCCEEDED and job.result is not None:
            payload["result"] = _public_result(job)
        elif job.terminal and job.error_code:
            code = job.error_code
            payload["error_code"] = code if _SAFE_CODE.fullmatch(code) else "failed"
        return payload

    def submit_mock_task(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(MockTaskRequest, arguments)
        try:
            job = self.store.submit(
                ctx,
                MOCK_CAPABILITY,
                {"duration_ms": request.duration_ms, "value": request.value},
                side_effect="none",
                idempotency_key=request.idempotency_key,
            )
        except JobConflict:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT) from None
        return _status(job)

    def get_job_status(self, ctx: TrustedContext, arguments: Any) -> Payload:
        job = self.store.get_for_owner(ctx, parse_arguments(JobRef, arguments).job_id)
        if job is None:
            raise _not_yours()
        return _status(job)

    def cancel_job(self, ctx: TrustedContext, arguments: Any) -> Payload:
        job = self.store.request_cancel(ctx, parse_arguments(JobRef, arguments).job_id)
        if job is None:
            raise _not_yours()
        return _status(job)

    def get_job_result(self, ctx: TrustedContext, arguments: Any) -> Payload:
        job = self.store.get_for_owner(ctx, parse_arguments(JobRef, arguments).job_id)
        if job is None:
            raise _not_yours()
        if job.purged_at is not None:
            raise PelError(ErrorCode.RESULT_EXPIRED, ReasonCode.NO_MATCHING_POLICY)
        if job.state is not JobState.SUCCEEDED or job.result is None:
            raise PelError(
                _UNFINISHED_RESULT.get(job.state, ErrorCode.INTERNAL_ERROR),
                ReasonCode.NO_MATCHING_POLICY,
            )
        return {
            "job_id": job.id,
            "state": job.state.value,
            "result": _public_result(job),
        }
