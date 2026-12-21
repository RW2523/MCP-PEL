"""Handlers for run_agent and list_agents (P7)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.agents.profiles import AgentProfile
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

Payload = dict[str, JsonValue]


class RunRequest(Contract):
    profile: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,40}$")]
    goal: Annotated[str, Field(min_length=1, max_length=2000)]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20
    idempotency_key: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")] = None


class NoArguments(Contract):
    pass


class AgentTools:
    def __init__(self, jobs: JobTools, profiles: Mapping[str, AgentProfile]) -> None:
        self._jobs = jobs
        self._profiles = profiles

    def run_agent(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(RunRequest, arguments, max_bytes=8_000)
        if request.profile not in self._profiles:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        job_arguments: dict[str, Any] = {"profile": request.profile, "goal": request.goal}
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
