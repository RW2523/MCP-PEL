"""The capabilities this gateway can expose in P1, authored and pinned here.

The published JSON Schemas are written by hand so they stay flat and readable
for MCP hosts. A test asserts that they accept exactly what the typed input
models accept.
"""

from __future__ import annotations

from typing import get_args

from pel_core.runtime.aggregate import AggregateField, Department, Operation
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

LIST_CAPABILITIES = CapabilityDefinition(
    name="list_capabilities",
    version="0.1.0",
    description="List the capabilities you are currently permitted to use on this server.",
    input_schema={"type": "object", "additionalProperties": False, "properties": {}},
    output_schema={
        "type": "object",
        "additionalProperties": False,
        "required": ["capabilities"],
        "properties": {
            "capabilities": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name", "version", "description"],
                    "properties": {
                        "name": {"type": "string"},
                        "version": {"type": "string"},
                        "description": {"type": "string"},
                    },
                },
            }
        },
    },
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.FIELD_PROJECTION}),
)

COMPUTE_PRIVATELY = CapabilityDefinition(
    name="compute_privately",
    version="0.1.0",
    description=(
        "Run a registered aggregate over a private dataset on the server and return only the "
        "approved aggregate value. Individual records are never returned."
    ),
    input_schema={
        "type": "object",
        "additionalProperties": False,
        "required": ["operation", "resource", "parameters"],
        "properties": {
            "operation": {"type": "string", "enum": list(get_args(Operation))},
            "resource": {"type": "string", "enum": ["finance_db"]},
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": ["field", "department"],
                "properties": {
                    "field": {"type": "string", "enum": list(get_args(AggregateField))},
                    "department": {"type": "string", "enum": list(get_args(Department))},
                },
            },
        },
    },
    output_schema={
        "type": "object",
        "additionalProperties": False,
        "required": ["status", "result", "release"],
        "properties": {
            "status": {"type": "string", "enum": ["succeeded"]},
            "result": {
                "type": "object",
                "additionalProperties": False,
                "required": ["department", "field", "operation", "value"],
                "properties": {
                    "department": {"type": "string"},
                    "field": {"type": "string"},
                    "operation": {"type": "string"},
                    "value": {"type": "integer"},
                },
            },
            "release": {
                "type": "object",
                "additionalProperties": False,
                "required": ["format", "policy_id", "receipt_id"],
                "properties": {
                    "format": {"type": "string", "enum": ["aggregate"]},
                    "policy_id": {"type": "string"},
                    "receipt_id": {"type": ["string", "null"]},
                },
            },
        },
    },
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.AGGREGATE}),
)

BUILTIN_CAPABILITIES = (LIST_CAPABILITIES, COMPUTE_PRIVATELY)
