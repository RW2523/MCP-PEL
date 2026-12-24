"""Handlers for run_workflow and list_workflows (P6.1)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import TYPE_CHECKING, Annotated, Any

from pydantic import Field, JsonValue

from pel_core.approvals import ApprovalStore, plan_digest
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.workflows import WorkflowTemplate

if TYPE_CHECKING:
    from pel_core.forecast import Forecast

Payload = dict[str, JsonValue]


class RunRequest(Contract):
    workflow: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,48}$")]
    inputs: dict[str, Annotated[str, Field(max_length=2000)]]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class NoArguments(Contract):
    pass


class ValidateRequest(Contract):
    workflow: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,48}$")]
    inputs: dict[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,48}$")],
                 Annotated[str, Field(max_length=2000)]]  # fmt: skip


class WorkflowTools:
    def __init__(
        self,
        jobs: JobTools,
        templates: Mapping[str, WorkflowTemplate],
        approvals: ApprovalStore | None = None,
        forecast: Forecast | None = None,
    ) -> None:
        self._jobs = jobs
        self._templates = templates
        self._approvals = approvals
        self._forecast = forecast
        self._permits: Callable[[TrustedContext, str], bool | None] = lambda ctx, name: False

    def bind_permits(self, permits: Callable[[TrustedContext, str], bool | None]) -> None:
        """The gateway's own per-tool check (``GatewayService.permits``), for validation."""
        self._permits = permits

    def run_workflow(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(RunRequest, arguments, max_bytes=8_000)
        template = self._templates.get(request.workflow)
        if template is None or set(request.inputs) != set(template.inputs):
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        for name, spec in template.inputs.items():
            value = request.inputs[name]
            if (spec.type == "enum" and value not in spec.values) or not (
                0 < len(value) <= spec.max_length
            ):
                raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        job_arguments: dict[str, Any] = {"workflow": template.key, "inputs": dict(request.inputs)}
        if not template.gated:
            return self._jobs.submit_job(ctx, "run_workflow", job_arguments, request.wait_seconds)
        if self._approvals is None:
            raise PelError(ErrorCode.NOT_INSTALLED, ReasonCode.UNREGISTERED_CAPABILITY)
        # prepare → approve → commit, bound to this exact plan.
        digest = plan_digest(template.key, template.digest, request.inputs, ctx)
        state = self._approvals.state(ctx, digest)
        if state.usable is None:
            if state.denied:
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.APPROVAL_DENIED)
            standing = template.standing_approval_days > 0
            scope: dict[str, Any] = {"workflow": template.key, "nodes": template.gated,
                                     "inputs": dict(request.inputs)}  # fmt: skip
            if standing:
                scope["standing"] = {"days": template.standing_approval_days,
                                     "runs": template.standing_approval_runs}  # fmt: skip
            pending = state.pending or self._approvals.request(
                ctx, digest, scope,
                max_uses=template.standing_approval_runs if standing else 1,
                ttl=timedelta(days=template.standing_approval_days) if standing else None,
            )  # fmt: skip
            raise PelError(
                ErrorCode.APPROVAL_REQUIRED, ReasonCode.APPROVAL_PENDING, review_id=pending
            )
        payload = self._jobs.submit_job(
            ctx, "run_workflow", {**job_arguments, "approval_id": state.usable}, 0
        )
        if not self._approvals.consume(state.usable, ctx, digest, str(payload["job_id"])):
            self._jobs.cancel(ctx, str(payload["job_id"]))
            raise PelError(ErrorCode.APPROVAL_REQUIRED, ReasonCode.APPROVAL_PENDING)
        return self._jobs.wait_for(ctx, str(payload["job_id"]), request.wait_seconds)

    def list_workflows(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(NoArguments, arguments)
        listed: list[JsonValue] = []
        for key in sorted(self._templates):
            template = self._templates[key]
            names = list[JsonValue](sorted(template.inputs))
            listed.append(
                {
                    "workflow": key,
                    "description": template.description,
                    "inputs": names,
                    "digest": template.digest,
                }
            )
        return {"workflows": listed}

    def validate_workflow(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Check a run without starting it (F1, ADR-0033): inputs, every step's permission now,
        whether its models can run, and the approval it needs. Writes nothing; a later run is
        authorized again from the start."""
        from pel_core.forecast import CAPABILITY_APPS, TOOL_JOBS

        request = parse_arguments(ValidateRequest, arguments, max_bytes=8_000)
        template = self._templates.get(request.workflow)
        problems: list[JsonValue] = []

        def problem(code: str, *, node: str | None = None, name: str | None = None) -> None:
            problems.append({"code": code, "node": node, "input": name})

        if template is None:
            problem("unknown_workflow")
            return {"workflow": request.workflow, "valid": False, "problems": problems,
                    "steps": [], "approval": "not_needed"}  # fmt: skip
        for name in sorted(set(template.inputs) - set(request.inputs)):
            problem("missing_input", name=name)
        for name in sorted(set(request.inputs) - set(template.inputs)):
            problem("unexpected_input", name=name)
        for name, spec in template.inputs.items():
            value = request.inputs.get(name)
            if value is None:
                continue
            if spec.type == "enum" and value not in spec.values:
                problem("input_not_allowed", name=name)
            elif not 0 < len(value) <= spec.max_length:
                problem("input_length", name=name)
        steps: list[JsonValue] = []
        for node in template.nodes:
            permitted = self._permits(ctx, node.capability)
            job = TOOL_JOBS.get(node.capability, node.capability)
            if job not in CAPABILITY_APPS:
                application = "none"
            elif self._forecast is None:
                application = "unknown"
            else:
                application = self._forecast.app_outlook(job)[0]
            if permitted is False:
                problem("step_not_permitted", node=node.id)
            if application == "unavailable" and node.fallback is None:
                problem("step_unavailable", node=node.id)
            steps.append({
                "node": node.id, "tool": node.capability, "permitted": permitted,
                "application": application, "fallback": node.fallback,
                "needs_approval": node.requires_approval,
            })  # fmt: skip
        approval = "not_needed"
        if template.gated:
            approval = "needed"
            inputs_ok = not any(
                p["code"] in {"missing_input", "unexpected_input", "input_not_allowed",
                              "input_length"}
                for p in problems if isinstance(p, dict)
            )  # fmt: skip
            if inputs_ok and self._approvals is not None:
                digest = plan_digest(template.key, template.digest, request.inputs, ctx)
                state = self._approvals.state(ctx, digest)  # a read: nothing is requested
                approval = ("approved" if state.usable else "pending" if state.pending
                            else "denied" if state.denied else "needed")  # fmt: skip
        return {"workflow": request.workflow, "valid": not problems, "problems": problems,
                "steps": steps, "approval": approval}  # fmt: skip
