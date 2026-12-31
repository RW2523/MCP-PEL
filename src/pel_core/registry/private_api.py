"""``list_private_apis`` and ``invoke_private_api`` (ADR-0052)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from pel_core.registry.analysis import _job_output
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

if TYPE_CHECKING:
    from pel_core.private_api.config import PrivateApi

MAX_PARAMETER_CHARS = 8_000
_API = {"type": "string", "pattern": "^[a-z][a-z0-9-]{1,40}$"}
_ACTION = {"type": "string", "pattern": "^[a-z][a-z0-9_]{1,40}$"}
_LABEL = {"type": "string", "enum": ["L0", "L1", "L2"]}

LIST_PRIVATE_APIS = CapabilityDefinition(
    name="list_private_apis",
    version="0.1.0",
    description=(
        "The private applications you may use, their actions, each action's parameters (as a JSON "
        "Schema in text) and whether it needs the owner's approval."
    ),
    input_schema=_closed({}, []),
    output_schema=_closed(
        {
            "apis": {
                "type": "array",
                "maxItems": 100,
                "items": _closed(
                    {
                        "api": _API,
                        "display_name": {"type": "string", "maxLength": 80},
                        "description": {"type": "string", "maxLength": 300},
                        "label": _LABEL,
                        "actions": {
                            "type": "array",
                            "maxItems": 40,
                            "items": _closed(
                                {
                                    "action": _ACTION,
                                    "description": {"type": "string", "maxLength": 300},
                                    "needs_approval": {"type": "boolean"},
                                    "parameters_schema": {"type": "string"},
                                },
                                ["action", "description", "needs_approval", "parameters_schema"],
                            ),
                        },
                    },
                    ["api", "display_name", "description", "label", "actions"],
                ),
            }
        },
        ["apis"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)


def private_api_result(apis: Mapping[str, PrivateApi]) -> dict[str, Any]:
    """The answer's shape: one of the reviewed shapes of this gateway's own actions."""
    shapes: list[Any] = [{"type": "null"}]
    for api in apis.values():
        for action in api.actions:
            if action.output_schema not in shapes:
                shapes.append(action.output_schema)
    return _closed(
        {
            "api": _API,
            "action": _ACTION,
            "status": {"type": "integer", "minimum": 200, "maximum": 299},
            "data": {"anyOf": shapes},
            "fields_left_out": {"type": "boolean"},
            "label": _LABEL,
        },
        ["api", "action", "status", "data", "fields_left_out", "label"],
    )


def private_api_capabilities(
    apis: Mapping[str, PrivateApi],
) -> tuple[CapabilityDefinition, CapabilityDefinition]:
    invoke = CapabilityDefinition(
        name="invoke_private_api",
        version="0.1.0",
        description=(
            "Call one listed action of a private application on this computer, with its "
            "parameters as JSON text. Anything that changes something waits for the owner's "
            "approval of exactly that call; call again once approved."
        ),
        input_schema=_closed(
            {
                "api": _API,
                "action": _ACTION,
                "parameters_json": {"type": "string", "minLength": 2,
                                    "maxLength": MAX_PARAMETER_CHARS},
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
            },
            ["api", "action"],
        ),
        output_schema=_job_output(private_api_result(apis)),
        side_effect=SideEffectClass.PRIVATE_WRITE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )  # fmt: skip
    return LIST_PRIVATE_APIS, invoke
