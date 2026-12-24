"""``preview_execution`` (F1, ADR-0033): what a call would do, without making it."""

from __future__ import annotations

from typing import Any

from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

APPROVALS = ["not_needed", "needed", "needed_unless_standing"]
_BOOL_OR_NULL: dict[str, Any] = {"type": ["boolean", "null"]}

PREVIEW_EXECUTION = CapabilityDefinition(
    name="preview_execution",
    version="0.1.0",
    description=(
        "Before calling a tool: whether you may, what it would change, whether it needs an "
        "approval, whether your arguments fit, and what to expect. Runs nothing, grants nothing."
    ),
    input_schema=_closed(
        {
            "tool": {"type": "string", "pattern": "^[a-z][a-z0-9_]{2,63}$"},
            "arguments_json": {"type": "string", "minLength": 2, "maxLength": 8000},
        },
        ["tool"],
    ),
    output_schema=_closed(
        {
            "tool": {"type": "string", "pattern": "^[a-z][a-z0-9_]{2,63}$"},
            "permitted": {"type": "boolean"},
            "side_effect": {
                "type": ["string", "null"],
                "enum": ["none", "private_write", "external_effect", None],
            },
            "destructive": _BOOL_OR_NULL,
            "reaches_outside": _BOOL_OR_NULL,
            "arguments_valid": _BOOL_OR_NULL,
            "runs_as_job": _BOOL_OR_NULL,
            "approval": {"type": ["string", "null"], "enum": [*APPROVALS, None]},
            "release_formats": {
                "type": "array",
                "maxItems": 8,
                "items": {"type": "string", "enum": [f.value for f in ReleaseFormat]},
            },
            "advice": {
                "type": ["string", "null"],
                "enum": [
                    "run_now",
                    "expect_wait",
                    "expect_cold_start",
                    "try_later",
                    "unavailable",
                    None,
                ],
            },
        },
        [
            "tool",
            "permitted",
            "side_effect",
            "destructive",
            "reaches_outside",
            "arguments_valid",
            "runs_as_job",
            "approval",
            "release_formats",
            "advice",
        ],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
