"""Agent worker capabilities (P7), generated from the loaded reviewed profiles."""

from __future__ import annotations

from collections.abc import Mapping

from pel_core.agents.profiles import AGENT_TOOLS, AgentProfile
from pel_core.registry.jobs import (
    AGENT_RESULT,
    APPLY_RESULT,
    CHANGE_ID_SCHEMA,
    JOB_ID_SCHEMA,
    STATE_SCHEMA,
    WAITING_SCHEMA,
    _closed,
)
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass


def agent_capabilities(
    profiles: Mapping[str, AgentProfile],
) -> tuple[CapabilityDefinition, CapabilityDefinition]:
    run = CapabilityDefinition(
        name="run_agent",
        version="0.1.0",
        description=(
            "Give a goal to a reviewed agent (see list_agents). A local model works in bounded "
            "turns; every tool call is authorized as a direct call would be, and code runs in a "
            "sandbox with no network. A coder also takes a registered repository and proposes a "
            "diff, applied only through apply_code_change."
        ),
        input_schema=_closed(
            {
                "profile": {"type": "string", "enum": sorted(profiles)},
                "goal": {"type": "string", "minLength": 1, "maxLength": 2000},
                "repository": {"type": "string", "pattern": "^[a-z][a-z0-9_]{2,40}$"},
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
                "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_-]{8,64}$"},
            },
            ["profile", "goal"],
        ),
        output_schema=_closed(
            {
                "job_id": JOB_ID_SCHEMA,
                "state": STATE_SCHEMA,
                "attempts": {"type": "integer"},
                "waiting_for": WAITING_SCHEMA,
                "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
                "result": AGENT_RESULT,
            },
            ["job_id", "state", "attempts"],
        ),
        side_effect=SideEffectClass.PRIVATE_WRITE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )
    listing = CapabilityDefinition(
        name="list_agents",
        version="0.1.0",
        description="List the reviewed agent profiles you can run, with their tools and limits.",
        input_schema=_closed({}, []),
        output_schema=_closed(
            {
                "agents": {
                    "type": "array",
                    "maxItems": 20,
                    "items": _closed(
                        {
                            "profile": {"type": "string"},
                            "description": {"type": "string", "maxLength": 300},
                            "tools": {
                                "type": "array",
                                "items": {"type": "string", "enum": sorted(AGENT_TOOLS)},
                            },
                            "max_turns": {"type": "integer"},
                            "max_seconds": {"type": "integer"},
                            "digest": {"type": "string"},
                        },
                        ["profile", "description", "tools", "max_turns", "max_seconds", "digest"],
                    ),
                }
            },
            ["agents"],
        ),
        side_effect=SideEffectClass.NONE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )
    return run, listing


def apply_code_change_capability() -> CapabilityDefinition:
    """Registered with the coder profile (E3, ADR-0023)."""
    return CapabilityDefinition(
        name="apply_code_change",
        version="0.1.0",
        description=(
            "Apply a change the coder agent proposed as one commit on a new local branch "
            "pel-coder/<change_id>. The first call returns APPROVAL_REQUIRED; a person reviews the "
            "exact diff and approves it on the Spark; call again. Nothing is pushed and the "
            "working tree is never changed."
        ),
        input_schema=_closed(
            {
                "change_id": CHANGE_ID_SCHEMA,
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
            },
            ["change_id"],
        ),
        output_schema=_closed(
            {
                "job_id": JOB_ID_SCHEMA,
                "state": STATE_SCHEMA,
                "attempts": {"type": "integer"},
                "waiting_for": WAITING_SCHEMA,
                "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
                "result": APPLY_RESULT,
            },
            ["job_id", "state", "attempts"],
        ),
        side_effect=SideEffectClass.PRIVATE_WRITE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )
