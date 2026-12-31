"""Handlers for run_agent and list_agents (P7), and apply_code_change (E3, ADR-0023)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.agents.profiles import AgentProfile
from pel_core.approvals import ApprovalStore
from pel_core.coding.apply import APPLY_CHANGE, APPLY_CODE_CHANGE, READ_CODE, may_use
from pel_core.coding.changes import ChangeStore, change_digest
from pel_core.coding.repositories import CodeRepository
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.policy.engine import PolicyEngine
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

Payload = dict[str, JsonValue]


class RunRequest(Contract):
    profile: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,40}$")]
    goal: Annotated[str, Field(min_length=1, max_length=2000)]
    repository: Annotated[str | None, Field(pattern=r"^[a-z][a-z0-9_]{2,40}$")] = None
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20
    idempotency_key: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")] = None


class ApplyRequest(Contract):
    change_id: Annotated[str, Field(pattern=r"^chg-[0-9a-f]{32}$")]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class NoArguments(Contract):
    pass


class CodeAccess:
    """What the gateway needs to admit coder jobs and approved changes (ADR-0023)."""

    def __init__(
        self,
        repositories: Mapping[str, CodeRepository],
        policy: PolicyEngine,
        changes: ChangeStore,
        approvals: ApprovalStore,
    ) -> None:
        self.repositories = repositories
        self.policy = policy
        self.changes = changes
        self.approvals = approvals


def _denied() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


class AgentTools:
    def __init__(
        self,
        jobs: JobTools,
        profiles: Mapping[str, AgentProfile],
        code: CodeAccess | None = None,
    ) -> None:
        self._jobs = jobs
        self._profiles = profiles
        self._code = code
        if code is not None:
            jobs.reads_repository = lambda ctx, name: may_use(
                code.policy, code.repositories.get(name), ctx, "run_agent", READ_CODE
            )

    def run_agent(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(RunRequest, arguments, max_bytes=8_000)
        profile = self._profiles.get(request.profile)
        if profile is None or profile.coding != (request.repository is not None):
            # A coder needs a repository; any other profile takes none.
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        job_arguments: dict[str, Any] = {"profile": request.profile, "goal": request.goal}
        if request.repository is not None:
            if self._code is None:
                raise PelError(ErrorCode.NOT_INSTALLED, ReasonCode.UNREGISTERED_CAPABILITY)
            repository = self._code.repositories.get(request.repository)
            if not may_use(self._code.policy, repository, ctx, "run_agent", READ_CODE):
                # An unknown repository and one this person may not use look the same.
                raise _denied()
            job_arguments["repository"] = request.repository
        return self._jobs.submit_job(
            ctx,
            "run_agent",
            job_arguments,
            request.wait_seconds,
            idempotency_key=request.idempotency_key,
        )

    def list_agents(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(NoArguments, arguments)
        listed: list[JsonValue] = []
        for key in sorted(self._profiles):
            profile = self._profiles[key]
            listed.append(
                {
                    "profile": key,
                    "description": profile.description,
                    "tools": list[JsonValue](profile.tools),
                    "max_turns": profile.max_turns,
                    "max_seconds": profile.max_seconds,
                    "digest": profile.digest,
                }
            )
        return {"agents": listed}

    def apply_code_change(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """prepare → approve → commit, bound to the exact diff (as gated workflows, P6.3)."""
        request = parse_arguments(ApplyRequest, arguments)
        if self._code is None:
            raise PelError(ErrorCode.NOT_INSTALLED, ReasonCode.UNREGISTERED_CAPABILITY)
        change = self._code.changes.get(ctx, request.change_id)
        if change is None:
            raise _denied()
        repository = self._code.repositories.get(change.repository)
        if not may_use(self._code.policy, repository, ctx, APPLY_CODE_CHANGE, APPLY_CHANGE):
            raise _denied()
        if change.status == "applied" and change.apply_job_id is not None:
            return self._jobs.wait_for(ctx, change.apply_job_id, request.wait_seconds)
        if change.status != "proposed":
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.STEP_FAILED)
        digest = change_digest(change, ctx)
        approvals = self._code.approvals
        state = approvals.state(ctx, digest)
        if state.usable is None:
            if state.denied:
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.APPROVAL_DENIED)
            pending = state.pending or approvals.request(
                ctx,
                digest,
                {
                    "action": APPLY_CODE_CHANGE,
                    "change": change.id,
                    "repository": change.repository,
                    "base_commit": change.base_commit,
                    "diff_sha256": change.diff_sha256,
                    "files": change.files,
                    "added": change.added,
                    "removed": change.removed,
                },
            )
            raise PelError(
                ErrorCode.APPROVAL_REQUIRED, ReasonCode.APPROVAL_PENDING, review_id=pending
            )
        # The job binds the approval to itself before it acts (ApplyCodeChange), so no worker can
        # run it unbound; the idempotency key makes a repeated call find the same job.
        return self._jobs.submit_approved(
            ctx, APPLY_CODE_CHANGE, {"change_id": change.id, "approval_id": state.usable},
            request.wait_seconds, side_effect="private_write",
            key=f"apply_{change.id[4:]}_{state.usable[4:20]}",
        )  # fmt: skip
