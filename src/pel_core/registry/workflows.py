"""Workflow capabilities (P6.1), generated from the loaded templates: only reviewed workflow
names and their typed inputs are accepted."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pel_core.registry.jobs import JOB_ID_SCHEMA, STATE_SCHEMA, WAITING_SCHEMA, _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass
from pel_core.workflows import WorkflowTemplate

LABELS = ["L0", "L1", "L2", "L3", "L4"]


def workflow_result_schema(templates: Mapping[str, WorkflowTemplate]) -> dict[str, Any]:
    names = sorted({name for t in templates.values() for name in t.outputs})
    value: dict[str, Any] = {"type": ["string", "integer", "number", "null"], "maxLength": 2000}
    return _closed(
        {
            "workflow": {"type": "string", "enum": sorted(templates)},
            "digest": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "outputs": {
                "type": "object",
                "additionalProperties": False,
                "properties": dict.fromkeys(names, value),
            },
            "label": {"type": "string", "enum": LABELS},
            "lineage": {
                "type": "array",
                "maxItems": 16,
                "items": _closed(
                    {
                        "node": {"type": "string", "maxLength": 40},
                        "capability": {"type": "string", "maxLength": 40},
                        "outcome": {
                            "type": "string",
                            "enum": ["succeeded", "unavailable", "resource_fallback"],
                        },
                        "label": {"type": ["string", "null"], "enum": [*LABELS, None]},
                        "receipt_id": {"type": "string", "maxLength": 64},
                        "document_ids": {
                            "type": "array",
                            "maxItems": 10,
                            "items": {"type": "string", "pattern": "^doc-[0-9a-f]{32}$"},
                        },
                    },
                    ["node", "capability", "outcome", "label"],
                ),
            },
            "fallbacks_used": {"type": "array", "maxItems": 8, "items": {"type": "string"}},
        },
        ["workflow", "digest", "outputs", "label", "lineage", "fallbacks_used"],
    )


VALIDATION_PROBLEMS = [
    "unknown_workflow", "missing_input", "unexpected_input", "input_not_allowed",
    "input_length", "step_not_permitted", "step_unavailable",
]  # fmt: skip
"""What ``validate_workflow`` may report, as codes only (F1, ADR-0033)."""
APPROVAL_STATES = ["not_needed", "needed", "pending", "approved", "denied"]


def validate_workflow_capability(
    templates: Mapping[str, WorkflowTemplate], inputs: dict[str, Any]
) -> CapabilityDefinition:
    node = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,48}$"}
    return CapabilityDefinition(
        name="validate_workflow",
        version="0.1.0",
        description=(
            "Check a workflow before running it: its inputs, whether you may use every step now, "
            "whether its models can run, and whether it needs an approval. Runs nothing."
        ),
        input_schema=_closed(
            {
                "workflow": {"type": "string", "enum": sorted(templates)},
                "inputs": {"type": "object", "additionalProperties": False, "properties": inputs},
            },
            ["workflow", "inputs"],
        ),
        output_schema=_closed(
            {
                "workflow": {"type": "string", "enum": sorted(templates)},
                "valid": {"type": "boolean"},
                "problems": {
                    "type": "array",
                    "maxItems": 32,
                    "items": _closed(
                        {
                            "code": {"type": "string", "enum": VALIDATION_PROBLEMS},
                            "node": {"type": ["string", "null"], "maxLength": 49},
                            "input": {"type": ["string", "null"], "maxLength": 49},
                        },
                        ["code", "node", "input"],
                    ),
                },
                "steps": {
                    "type": "array",
                    "maxItems": 32,
                    "items": _closed(
                        {
                            "node": node,
                            "tool": node,
                            "permitted": {"type": ["boolean", "null"]},
                            "application": {
                                "type": "string",
                                "enum": ["none", "ready", "cold", "unavailable", "unknown"],
                            },
                            "fallback": {"type": ["string", "null"], "maxLength": 49},
                            "needs_approval": {"type": "boolean"},
                        },
                        ["node", "tool", "permitted", "application", "fallback", "needs_approval"],
                    ),
                },
                "approval": {"type": "string", "enum": APPROVAL_STATES},
            },
            ["workflow", "valid", "problems", "steps", "approval"],
        ),
        side_effect=SideEffectClass.NONE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )


def workflow_capabilities(
    templates: Mapping[str, WorkflowTemplate],
) -> tuple[CapabilityDefinition, CapabilityDefinition, CapabilityDefinition]:
    inputs: dict[str, Any] = {}
    for template in templates.values():
        for name, spec in template.inputs.items():
            schema: dict[str, Any] = (
                {"type": "string", "enum": list(spec.values)}
                if spec.type == "enum"
                else {"type": "string", "minLength": 1, "maxLength": spec.max_length}
            )
            if name in inputs and inputs[name] != schema:
                schema = {"type": "string", "minLength": 1, "maxLength": 2000}
            inputs[name] = schema
    run = CapabilityDefinition(
        name="run_workflow",
        version="0.1.0",
        description=(
            "Run one reviewed multi-step workflow. Every step is authorized on its own; results "
            "carry their label and lineage. See list_workflows for names and inputs."
        ),
        input_schema=_closed(
            {
                "workflow": {"type": "string", "enum": sorted(templates)},
                "inputs": {"type": "object", "additionalProperties": False, "properties": inputs},
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
            },
            ["workflow", "inputs"],
        ),
        output_schema=_closed(
            {
                "job_id": JOB_ID_SCHEMA,
                "state": STATE_SCHEMA,
                "attempts": {"type": "integer"},
                "waiting_for": WAITING_SCHEMA,
                "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
                "result": workflow_result_schema(templates),
            },
            ["job_id", "state", "attempts"],
        ),
        side_effect=SideEffectClass.PRIVATE_WRITE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )
    listing = CapabilityDefinition(
        name="list_workflows",
        version="0.1.0",
        description="List the reviewed workflows you can run, with their inputs.",
        input_schema=_closed({}, []),
        output_schema=_closed(
            {
                "workflows": {
                    "type": "array",
                    "maxItems": 50,
                    "items": _closed(
                        {
                            "workflow": {"type": "string"},
                            "description": {"type": "string", "maxLength": 300},
                            "inputs": {"type": "array", "items": {"type": "string"}},
                            "digest": {"type": "string"},
                        },
                        ["workflow", "description", "inputs", "digest"],
                    ),
                }
            },
            ["workflows"],
        ),
        side_effect=SideEffectClass.NONE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )
    return run, listing, validate_workflow_capability(templates, inputs)
