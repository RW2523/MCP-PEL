"""Computer automation tools (ADR-0048)."""

from __future__ import annotations

from typing import Any

from pel_core.registry.jobs import JOB_ID_SCHEMA, STATE_SCHEMA, _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

_TARGET = {"type": "string", "pattern": "^[a-z][a-z0-9-]{1,40}$"}
_SESSION = {"session_id": JOB_ID_SCHEMA}
_EFFECTS = ["open", "read", "type", "screenshot", "navigate", "submit", "send", "delete",
            "download", "upload", "command", "unknown"]  # fmt: skip
_ENDED = ["finished", "approval_denied", "approval_expired", "too_many_refused", "step_limit",
          "time_limit", "left_allowed_sites", "page_changed"]  # fmt: skip
_ACTIONS: dict[str, Any] = {
    "type": "array",
    "maxItems": 50,
    "items": _closed(
        {
            "n": {"type": "integer", "minimum": 1, "maximum": 50},
            "action": {"type": "string", "enum": ["open", "read", "type", "click", "screenshot",
                                                  "send", "delete", "download", "upload",
                                                  "command", "malformed"]},
            "effect": {"type": "string", "enum": _EFFECTS},
            "outcome": {"type": "string", "pattern": "^[a-z][a-z_]{1,39}$"},
        },
        ["n", "action", "effect", "outcome"],
    ),
}  # fmt: skip
_SCREENSHOTS = {
    "type": "array",
    "maxItems": 8,
    "items": {"type": "string", "pattern": "^art-[0-9a-f]{32}$"},
}
BROWSER_TASK_RESULT: dict[str, Any] = _closed(
    {
        "target": _TARGET,
        "simulated": {"type": "boolean"},
        "ended": {"type": "string", "enum": _ENDED},
        "answer": {"type": ["string", "null"], "maxLength": 800},
        "grounded": {"type": "boolean"},
        "label": {"type": "string", "enum": ["L0", "L1", "L2"]},
        "steps": {"type": "integer", "minimum": 0, "maximum": 50},
        "actions": _ACTIONS,
        "screenshots": _SCREENSHOTS,
    },
    ["target", "simulated", "ended", "answer", "grounded", "label", "steps", "actions",
     "screenshots"],
)  # fmt: skip

LIST_AUTOMATION_TARGETS = CapabilityDefinition(
    name="list_automation_targets",
    version="0.1.0",
    description=(
        "The reviewed targets a browser task may use: sites, what is allowed without asking, "
        "what needs an approval, and limits. A target marked simulated is not a real computer."
    ),
    input_schema=_closed({}, []),
    output_schema=_closed(
        {
            "targets": {
                "type": "array",
                "maxItems": 50,
                "items": _closed(
                    {
                        "target": _TARGET,
                        "display_name": {"type": "string", "maxLength": 80},
                        "description": {"type": "string", "maxLength": 300},
                        "simulated": {"type": "boolean"},
                        "sites": {"type": "array", "maxItems": 20,
                                  "items": {"type": "string", "maxLength": 253}},
                        "allowed": {"type": "array", "maxItems": 12,
                                    "items": {"type": "string", "enum": _EFFECTS}},
                        "needs_approval": {"type": "array", "maxItems": 12,
                                           "items": {"type": "string", "enum": _EFFECTS}},
                        "max_steps": {"type": "integer"},
                        "max_minutes": {"type": "integer"},
                    },
                    ["target", "display_name", "description", "simulated", "sites", "allowed",
                     "needs_approval", "max_steps", "max_minutes"],
                ),
            }
        },
        ["targets"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)  # fmt: skip
EXECUTE_BROWSER_TASK = CapabilityDefinition(
    name="execute_browser_task",
    version="0.1.0",
    description=(
        "Run one task in the browser of a reviewed target. Starting needs the owner's approval of "
        "the exact task; call again once approved. Every submission or other consequential action "
        "then stops for its own approval. Prefer a direct tool when one can do the task."
    ),
    input_schema=_closed(
        {"target": _TARGET, "task": {"type": "string", "minLength": 1, "maxLength": 1000}},
        ["target", "task"],
    ),
    output_schema=_closed(
        {**_SESSION, "state": STATE_SCHEMA, "simulated": {"type": "boolean"}},
        ["session_id", "state", "simulated"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
GET_COMPUTER_SESSION = CapabilityDefinition(
    name="get_computer_session",
    version="0.1.0",
    description=(
        "Progress of your automation session: its steps, the approval it waits for, the ids of "
        "its screenshots (opened in the managed viewer only) and, once finished, the result."
    ),
    input_schema=_closed(dict(_SESSION), ["session_id"]),
    output_schema=_closed(
        {
            **_SESSION,
            "state": STATE_SCHEMA,
            "error_code": {"type": ["string", "null"], "pattern": "^[a-z][a-z0-9_]{0,47}$"},
            "progress": {
                "oneOf": [
                    {"type": "null"},
                    _closed(
                        {
                            "target": _TARGET,
                            "simulated": {"type": "boolean"},
                            "step": {"type": "integer", "minimum": 0, "maximum": 50},
                            "max_steps": {"type": "integer", "minimum": 1, "maximum": 50},
                            "seconds_left": {"type": ["integer", "null"], "minimum": 0},
                            "waiting": {
                                "oneOf": [
                                    {"type": "null"},
                                    _closed(
                                        {
                                            "approval_id": {
                                                "type": "string",
                                                "pattern": "^apr-[0-9a-f]{32}$",
                                            },
                                            "effect": {"type": "string", "enum": _EFFECTS},
                                            "seconds": {"type": "integer", "minimum": 0},
                                        },
                                        ["approval_id", "effect", "seconds"],
                                    ),
                                ]
                            },
                            "actions": _ACTIONS,
                            "screenshots": _SCREENSHOTS,
                        },
                        ["target", "simulated", "step", "max_steps", "seconds_left", "waiting",
                         "actions", "screenshots"],
                    ),
                ]
            },
            "result": {"oneOf": [{"type": "null"}, BROWSER_TASK_RESULT]},
        },
        ["session_id", "state", "error_code", "progress", "result"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)  # fmt: skip
STOP_COMPUTER_SESSION = CapabilityDefinition(
    name="stop_computer_session",
    version="0.1.0",
    description="Stop your automation session. What it already did on the target is not undone.",
    input_schema=_closed(dict(_SESSION), ["session_id"]),
    output_schema=_closed({**_SESSION, "state": STATE_SCHEMA}, ["session_id", "state"]),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    destructive=True,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
AUTOMATION_CAPABILITIES = (
    LIST_AUTOMATION_TARGETS,
    EXECUTE_BROWSER_TASK,
    GET_COMPUTER_SESSION,
    STOP_COMPUTER_SESSION,
)
