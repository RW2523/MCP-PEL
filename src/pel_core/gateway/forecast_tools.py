"""``estimate_job_resources`` (E7, ADR-0026): what to expect before starting a job."""

from __future__ import annotations

from collections.abc import Collection
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.errors import PelError
from pel_core.forecast import TOOL_JOBS, Forecast
from pel_core.guard import parse_arguments
from pel_core.policy.engine import PolicyEngine
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext


class EstimateRequest(Contract):
    tool: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,40}$")]


class ForecastTools:
    def __init__(self, forecast: Forecast, policy: PolicyEngine, tools: Collection[str]) -> None:
        self._forecast = forecast
        self._policy = policy
        self._tools = frozenset(tools)

    def estimate_job_resources(self, ctx: TrustedContext, arguments: Any) -> dict[str, JsonValue]:
        tool = parse_arguments(EstimateRequest, arguments).tool
        # Only for a job tool this person may run now: otherwise it looks like no tool at all.
        if tool not in self._tools or not self._policy.allow_execution(ctx, tool).allowed:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        estimate = self._forecast.estimate(TOOL_JOBS.get(tool, tool))
        return {**estimate, "tool": tool, "capability": estimate["capability"]}
