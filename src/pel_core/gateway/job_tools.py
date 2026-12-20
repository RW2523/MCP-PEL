"""Handlers for the job capabilities. Called by GatewayService after identity and the policy
check for the tool, so each call is reauthorized from scratch.

Ownership is the second check: a job that belongs to someone else (another user, tenant or
agent) is answered exactly like a job id that does not exist.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.jobs import Job, JobConflict, JobState, PostgresJobStore
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

MOCK_CAPABILITY = "mock_long_task"
JOB_POLICY_NAMES = {MOCK_CAPABILITY: "submit_mock_task"}
"""Which public capability's policy governs each internal job capability (for grants)."""
Payload = dict[str, JsonValue]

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


class JobRef(Contract):
    job_id: Annotated[str, Field(pattern=r"^job-[0-9a-f]{32}$")]


def _status(job: Job) -> Payload:
    return {"job_id": job.id, "state": job.state.value, "attempts": job.attempts}


def _not_yours() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


class JobTools:
    def __init__(self, store: PostgresJobStore) -> None:
        self.store = store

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
        if job.state is not JobState.SUCCEEDED or job.result is None:
            raise PelError(
                _UNFINISHED_RESULT.get(job.state, ErrorCode.INTERNAL_ERROR),
                ReasonCode.NO_MATCHING_POLICY,
            )
        return {
            "job_id": job.id,
            "state": job.state.value,
            "result": {"value": int(job.result["value"])},
        }
