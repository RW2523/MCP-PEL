"""Scheduled task tools (E5a, ADR-0025)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pel_core.registry.jobs import JOB_ID_SCHEMA, _closed
from pel_core.schedules import MAX_EVERY_MINUTES, MAX_RUNS, MIN_EVERY_MINUTES, SCHEDULABLE
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

_ID = {"type": "string", "pattern": "^sch-[0-9a-f]{32}$"}
_WHEN = {"type": ["string", "null"], "maxLength": 40}
SCHEDULE_OUT: dict[str, Any] = _closed(
    {
        "schedule_id": _ID,
        "capability": {"type": "string", "enum": list(SCHEDULABLE)},
        "every_minutes": {"type": ["integer", "null"]},
        "daily_at": {"type": ["string", "null"], "maxLength": 5},
        "timezone": {"type": "string", "maxLength": 64},
        "max_runs": {"type": "integer"},
        "runs": {"type": "integer"},
        "status": {"type": "string", "enum": ["active", "ended"]},
        "ended_reason": {"type": ["string", "null"], "maxLength": 41},
        "next_run_at": _WHEN,
        "recent_runs": {
            "type": "array",
            "maxItems": 5,
            "items": _closed(
                {
                    "at": _WHEN,
                    "outcome": {"type": "string", "maxLength": 41},
                    "job_id": {"oneOf": [{"type": "null"}, JOB_ID_SCHEMA]},
                },
                ["at", "outcome", "job_id"],
            ),
        },
    },
    ["schedule_id", "capability", "every_minutes", "daily_at", "timezone", "max_runs", "runs",
     "status", "ended_reason", "next_run_at"],
)  # fmt: skip


def schedule_task_capability(schemas: Mapping[str, Mapping[str, Any]]) -> CapabilityDefinition:
    """``schedule_task`` for the schedulable capabilities this gateway offers. ``arguments`` must
    match one of their closed input schemas, without the per-run ``wait_seconds`` and
    ``idempotency_key``."""
    shapes = []
    for name in SCHEDULABLE:
        if name not in schemas:
            continue
        schema = dict(schemas[name])
        properties = {
            k: v for k, v in dict(schema.get("properties", {})).items()
            if k not in ("wait_seconds", "idempotency_key")
        }  # fmt: skip
        required = [r for r in schema.get("required", []) if r in properties]
        shapes.append({**schema, "properties": properties, "required": required})
    return CapabilityDefinition(
        name="schedule_task",
        version="0.1.0",
        description=(
            "Run one of your jobs (run_workflow, run_agent, ask or generate_text, with fixed "
            "arguments) every N minutes (15 or more) or daily at a time in a time zone. Each run "
            "is checked as a direct call; the schedule ends with the grant it was made under."
        ),
        input_schema=_closed(
            {
                "capability": {"type": "string", "enum": [n for n in SCHEDULABLE if n in schemas]},
                "arguments": {"anyOf": shapes},
                "every_minutes": {
                    "type": "integer",
                    "minimum": MIN_EVERY_MINUTES,
                    "maximum": MAX_EVERY_MINUTES,
                },
                "daily_at": {"type": "string", "pattern": "^([01][0-9]|2[0-3]):[0-5][0-9]$"},
                "timezone": {"type": "string", "maxLength": 64},
                "max_runs": {"type": "integer", "minimum": 1, "maximum": MAX_RUNS},
            },
            ["capability", "arguments"],
        ),
        output_schema=SCHEDULE_OUT,
        side_effect=SideEffectClass.PRIVATE_WRITE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )


LIST_SCHEDULES = CapabilityDefinition(
    name="list_schedules",
    version="0.1.0",
    description="List your schedules (at most 50) with their last runs and the jobs they started.",
    input_schema=_closed({}, []),
    output_schema=_closed(
        {"schedules": {"type": "array", "maxItems": 50, "items": SCHEDULE_OUT}}, ["schedules"]
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
CANCEL_SCHEDULE = CapabilityDefinition(
    name="cancel_schedule",
    version="0.1.0",
    description="End one of your schedules now; its saved arguments are erased.",
    input_schema=_closed({"schedule_id": _ID}, ["schedule_id"]),
    output_schema=SCHEDULE_OUT,
    side_effect=SideEffectClass.PRIVATE_WRITE,
    destructive=True,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)


def schedule_capabilities(
    schemas: Mapping[str, Mapping[str, Any]],
) -> tuple[CapabilityDefinition, ...]:
    return (schedule_task_capability(schemas), LIST_SCHEDULES, CANCEL_SCHEDULE)
