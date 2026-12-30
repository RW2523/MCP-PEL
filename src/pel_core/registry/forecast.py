"""``estimate_job_resources`` (E7, ADR-0026)."""

from __future__ import annotations

from collections.abc import Sequence

from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

_SECONDS = {"type": ["integer", "null"], "minimum": 0}


def estimate_capability(tools: Sequence[str]) -> CapabilityDefinition:
    return CapabilityDefinition(
        name="estimate_job_resources",
        version="0.1.0",
        description=(
            "Before starting a job tool you may use: whether its model application is ready, "
            "cold (starting it can take 2 to 5 minutes) or unavailable, how busy its worker pool "
            "is, a typical run time from the last 7 days (null if too few), and advice. "
            "Measured, never a promise."
        ),
        input_schema=_closed({"tool": {"type": "string", "enum": sorted(tools)}}, ["tool"]),
        output_schema=_closed(
            {
                "tool": {"type": "string", "maxLength": 41},
                "capability": {"type": "string", "maxLength": 41},
                "advice": {
                    "type": "string",
                    "enum": [
                        "run_now",
                        "expect_wait",
                        "expect_cold_start",
                        "try_later",
                        "unavailable",
                    ],
                },
                "application": {"type": "string", "enum": ["none", "ready", "cold", "unavailable"]},
                "application_reason": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,40}$"},
                "pool_load": {"type": ["string", "null"], "enum": ["idle", "busy", "full", None]},
                "expected_wait": {
                    "type": "string",
                    "enum": [
                        "none",
                        "under_1_min",
                        "1_to_5_min",
                        "over_5_min",
                        "refused_until_room",
                        "unknown",
                    ],
                },
                "typical_run_seconds": _SECONDS,
                "slow_run_seconds": _SECONDS,
                "gpu_hot": {"type": ["boolean", "null"]},
            },
            [
                "tool",
                "capability",
                "advice",
                "application",
                "application_reason",
                "pool_load",
                "expected_wait",
                "typical_run_seconds",
                "slow_run_seconds",
                "gpu_hot",
            ],
        ),
        side_effect=SideEffectClass.NONE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )
