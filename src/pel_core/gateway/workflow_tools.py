"""Handlers for run_workflow and list_workflows (P6.1)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.workflows import WorkflowTemplate

Payload = dict[str, JsonValue]


class RunRequest(Contract):
    workflow: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,48}$")]
    inputs: dict[str, Annotated[str, Field(max_length=2000)]]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class NoArguments(Contract):
    pass


class WorkflowTools:
    def __init__(self, jobs: JobTools, templates: Mapping[str, WorkflowTemplate]) -> None:
        self._jobs = jobs
        self._templates = templates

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
        return self._jobs.submit_job(
            ctx,
            "run_workflow",
            {"workflow": template.key, "inputs": dict(request.inputs)},
            request.wait_seconds,
        )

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
