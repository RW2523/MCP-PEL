"""``preview_execution`` (F1, ADR-0033).

It asks the same checks a call would (``GatewayService.permits``), validates the arguments against
the tool's own input schema and reads the forecast, but never calls a handler, starts an
application or requests an approval. A preview is not an approval: the real call is authorized
again from the start. A tool the caller may not use previews exactly like one that does not exist.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Annotated, Any, cast

from jsonschema import Draft202012Validator
from pydantic import Field, JsonValue

from pel_core.forecast import TOOL_JOBS
from pel_core.guard import parse_arguments
from pel_core.jobs.pools import JOB_CAPABILITIES
from pel_core.schemas import CapabilityDefinition, Contract, TrustedContext

if TYPE_CHECKING:
    from pel_core.forecast import Forecast
    from pel_core.workflows import WorkflowTemplate

Payload = dict[str, JsonValue]
APPROVAL_TOOLS = {
    "send_agent_notification": "needed_unless_standing",
    "apply_code_change": "needed",
    "execute_browser_task": "needed",
    "invoke_private_api": "needed_unless_read",
}
"""Tools that never run without a person's approval of the exact content (ADR-0023, ADR-0027)."""
LEDGER_TOOLS = frozenset({"compute_privately", "compare_privately"})
"""Tools whose releases the cumulative release ledger records (the service's two commits)."""


def _names(schema: Mapping[str, Any]) -> list[JsonValue]:
    properties = schema.get("properties")
    return sorted(properties)[:64] if isinstance(properties, dict) else []


def _mentions(schema: Any, field: str) -> bool:
    if isinstance(schema, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict) and field in properties:
            return True
        return any(_mentions(v, field) for v in schema.values())
    if isinstance(schema, list):
        return any(_mentions(v, field) for v in schema)
    return False


def disclosure(definition: CapabilityDefinition) -> Payload:
    """What could leave, from the tool's declarations alone (D1, owner decision 2026-12-26):
    the data is never read, so a preview cannot probe it and costs nothing in the ledger."""
    from pel_core.workflows.templates import OUTPUT_LABELS

    output: dict[str, Any] = dict(definition.output_schema)
    properties = output.get("properties")
    result = properties.get("result") if isinstance(properties, dict) else None
    destinations: list[JsonValue] = ["caller"]
    if _mentions(output, "artifact_id"):
        destinations.append("managed_viewer")  # stored files open only in the managed viewer
    if definition.open_world:
        destinations.append("outside_spark")  # through the egress gateway only (ADR-0027)
    return {
        "fields": _names(output),
        "result_fields": _names(result) if isinstance(result, dict) else [],
        "output_label": OUTPUT_LABELS.get(definition.name, "inherits_inputs"),
        "destinations": destinations,
        "ledger_recorded": definition.name in LEDGER_TOOLS,
    }


class PreviewRequest(Contract):
    tool: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")]
    arguments_json: Annotated[str | None, Field(min_length=2, max_length=8000)] = None


class PreviewTools:
    def __init__(
        self,
        templates: Mapping[str, WorkflowTemplate] | None = None,
        forecast: Forecast | None = None,
        private_reads: Callable[[TrustedContext, str, str], bool | None] | None = None,
    ) -> None:
        self._templates = dict(templates or {})
        self._forecast = forecast
        # From the reviewed file alone, and only what list_private_apis shows this caller too.
        self._private_reads = private_reads
        self._lookup: Callable[[str], CapabilityDefinition | None] = lambda name: None
        self._permits: Callable[[TrustedContext, str], bool | None] = lambda ctx, name: False

    def bind(
        self,
        lookup: Callable[[str], CapabilityDefinition | None],
        permits: Callable[[TrustedContext, str], bool | None],
    ) -> None:
        self._lookup = lookup
        self._permits = permits

    def preview_execution(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(PreviewRequest, arguments, max_bytes=12_000)
        definition = self._lookup(request.tool)
        if definition is None or self._permits(ctx, definition.name) is not True:
            return {
                "tool": request.tool, "permitted": False, "side_effect": None,
                "destructive": None, "reaches_outside": None, "arguments_valid": None,
                "runs_as_job": None, "approval": None, "release_formats": [],
                "disclosure": None, "advice": None,
            }  # fmt: skip
        parsed: Any = None
        valid: bool | None = None
        if request.arguments_json is not None:
            try:
                parsed = json.loads(request.arguments_json)
            except ValueError:
                parsed = None
            valid = isinstance(parsed, dict) and Draft202012Validator(
                dict(definition.input_schema)
            ).is_valid(parsed)
        approval = APPROVAL_TOOLS.get(definition.name, "not_needed")
        reads = self._private_reads
        if reads and definition.name == "invoke_private_api" and valid and isinstance(parsed, dict):
            only_reads = reads(ctx, str(parsed.get("api")), str(parsed.get("action")))
            if only_reads is not None:
                approval = "not_needed" if only_reads else "needed"
        if definition.name == "run_workflow" and valid and isinstance(parsed, dict):
            template = self._templates.get(str(parsed.get("workflow")))
            if template is not None and template.gated:
                approval = "needed_unless_standing" if template.standing_approval_days else "needed"
        job = TOOL_JOBS.get(definition.name, definition.name)
        as_job = job in JOB_CAPABILITIES
        advice = None
        if as_job and self._forecast is not None:
            advice = str(self._forecast.estimate(job)["advice"])
        return {
            "tool": definition.name,
            "permitted": True,
            "side_effect": definition.side_effect.value,
            "destructive": definition.destructive,
            "reaches_outside": definition.open_world,
            "arguments_valid": valid,
            "runs_as_job": as_job,
            "approval": approval,
            "release_formats": cast(
                "list[JsonValue]", sorted(f.value for f in definition.release_formats)
            ),
            "disclosure": disclosure(definition),
            "advice": advice,
        }
