"""Handlers for the computer automation tools (ADR-0048). They list, start, read and stop; every
action inside a session is judged by the job itself."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.approvals import ApprovalStore
from pel_core.automation.contract import printable
from pel_core.automation.session import (
    EXECUTE_BROWSER_TASK,
    MAX_TASK_CHARS,
    AutomationSessions,
    start_digest,
)
from pel_core.automation.targets import AutomationTarget
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

Payload = dict[str, JsonValue]


class _NoArguments(Contract):
    pass


class TaskRequest(Contract):
    target: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")]
    task: Annotated[str, Field(min_length=1, max_length=MAX_TASK_CHARS)]


class SessionRequest(Contract):
    session_id: Annotated[str, Field(pattern=r"^job-[0-9a-f]{32}$")]


def _denied() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


class AutomationTools:
    def __init__(
        self,
        jobs: JobTools,
        targets: Mapping[str, AutomationTarget],
        approvals: ApprovalStore,
        sessions: AutomationSessions,
    ) -> None:
        self._jobs = jobs
        self._targets = targets
        self._approvals = approvals
        self._sessions = sessions

    def _session(self, ctx: TrustedContext, arguments: Any) -> Job:
        session_id = parse_arguments(SessionRequest, arguments).session_id
        job = self._jobs.store.get_for_owner(ctx, session_id)
        if job is None or job.capability != EXECUTE_BROWSER_TASK:
            raise _denied()  # someone else's session looks like none
        return job

    def list_automation_targets(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        return {"targets": [
            {"target": t.id, "display_name": t.display_name, "description": t.description,
             "simulated": t.controller == "synthetic", "sites": list[JsonValue](t.sites),
             "allowed": list[JsonValue](t.allow), "needs_approval": list[JsonValue](t.approve),
             "max_steps": t.max_steps, "max_minutes": t.max_minutes}
            for t in self._targets.values()
        ]}  # fmt: skip

    def execute_browser_task(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """prepare → the owner approves the exact task → start."""
        request = parse_arguments(TaskRequest, arguments, max_bytes=8_000)
        if ctx.agent_id is not None:
            raise _denied()  # only a person starts a session
        target = self._targets.get(request.target)
        if target is None:
            raise _denied()
        if printable(request.task) != request.task:  # the owner must read exactly what runs
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        digest = start_digest(target, request.task, ctx)
        state = self._approvals.state(ctx, digest)
        if state.usable is None:
            if state.denied:
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.APPROVAL_DENIED)
            pending = state.pending or self._approvals.request(ctx, digest, {
                "action": EXECUTE_BROWSER_TASK, "target": target.id,
                "target_digest": target.digest, "simulated": target.controller == "synthetic",
                "sites": list(target.sites), "task": request.task,
            })  # fmt: skip
            raise PelError(
                ErrorCode.APPROVAL_REQUIRED, ReasonCode.APPROVAL_PENDING, review_id=pending
            )
        payload = self._jobs.submit_job(
            ctx, EXECUTE_BROWSER_TASK,
            {"target": target.id, "task": request.task, "approval_id": state.usable},
            0, side_effect="private_write", idempotency_key=f"browser_{state.usable[4:36]}",
        )  # fmt: skip
        return {"session_id": payload["job_id"], "state": payload["state"],
                "simulated": target.controller == "synthetic"}  # fmt: skip

    def get_computer_session(self, ctx: TrustedContext, arguments: Any) -> Payload:
        job = self._session(ctx, arguments)
        result = None
        if job.state is JobState.SUCCEEDED:  # the same release checks as get_job_result
            result = self._jobs.get_job_result(ctx, {"job_id": job.id})["result"]
        code = job.error_code if job.terminal and job.error_code else None
        progress = None if job.terminal else self._sessions.read(job.id, ctx)
        return {"session_id": job.id, "state": job.state.value,
                "error_code": code, "progress": progress, "result": result}  # fmt: skip

    def stop_computer_session(self, ctx: TrustedContext, arguments: Any) -> Payload:
        job = self._session(ctx, arguments)
        stopped = self._jobs.store.request_cancel(ctx, job.id)
        return {"session_id": job.id, "state": (stopped or job).state.value}
