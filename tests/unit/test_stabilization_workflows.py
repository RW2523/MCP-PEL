"""Workflow and agent fixes from the stabilization audit (R13, R14, R15).

R13: a fallback node that was itself unavailable raised ``Unavailable`` out of the workflow
     handler instead of failing the run as a step failure.
R14: ``compare_privately`` had no fixed output label in workflows (it inherited L0 from its
     inputs) while agents labelled it L1. Both now use one table.
R15: list values in workflow arguments were never type-checked.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from tests.unit.test_workflow_engine import (
    GRANT,
    PAIR,
    Issuer,
    Ledger,
    Owners,
    Service,
    Texts,
    Verifier,
    job,
)

from pel_core.agents.runner import AGENT_LABELS
from pel_core.jobs.worker import HandlerFailed
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.registry.documents import DOCUMENT_CAPABILITIES
from pel_core.registry.jobs import INFERENCE_CAPABILITIES
from pel_core.workflows import TemplateError, WorkflowTemplate, validate_template
from pel_core.workflows.engine import WorkflowEngine
from pel_core.workflows.templates import OUTPUT_LABELS, static_label

CAPS = {
    c.name: c
    for c in (*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES, *INFERENCE_CAPABILITIES,
              *DOCUMENT_CAPABILITIES)
}  # fmt: skip


def _template(raw: dict[str, Any]) -> WorkflowTemplate:
    return validate_template(WorkflowTemplate.model_validate(raw, strict=False), CAPS)


def test_an_unavailable_fallback_fails_the_run_as_a_step_failure() -> None:
    raw: dict[str, Any] = copy.deepcopy(PAIR)
    # Node a's fallback is a second model call that fails the same way (max_tokens 10 = node a).
    raw["nodes"][1] = {"id": "a_fixed", "capability": "generate_text",
                       "arguments": {"prompt": "$input.topic", "max_tokens": 10}}  # fmt: skip
    fakes: dict[str, Any] = {
        "owners": Owners(), "issuer": Issuer(), "verifier": Verifier(), "resources": Ledger(2),
    }  # fmt: skip
    built = WorkflowEngine(
        templates={"pair_v1": _template(raw)}, service=Service(),
        handlers={"generate_text": Texts(fail="app_failed", only_node_a=True)}, **fakes,
    )  # fmt: skip
    with pytest.raises(HandlerFailed, match="workflow_step_failed"):
        built(job(), lambda: False, GRANT)


def test_compare_privately_output_is_l1_in_workflows_and_agents() -> None:
    raw = {
        "id": "check", "version": 1, "description": "a yes/no, worded", "max_parallel": 1,
        "inputs": {"department": {"type": "enum", "values": ["engineering"]}},
        "nodes": [
            {"id": "above", "capability": "compare_privately",
             "arguments": {"resource": "finance_db", "operation": "calculate_average",
                           "parameters": {"field": "salary_usd",
                                          "department": "$input.department"},
                           "comparison": "above", "threshold": 100000}},
            {"id": "say", "capability": "format_text", "depends_on": ["above"],
             "arguments": {"text": "holds: {{node.above.result.holds}}"}},
        ],
        "outputs": {"text": "$node.say.result.text"},
    }  # fmt: skip
    template = _template(raw)
    assert static_label(template, "above") == "L1"
    assert static_label(template, "say") == "L1"  # before the fix: L0
    assert AGENT_LABELS is OUTPUT_LABELS  # one table, so the two cannot drift apart again


def _with_list(value: Any, key: str = "prompt") -> dict[str, Any]:
    raw: dict[str, Any] = copy.deepcopy(PAIR)
    raw["nodes"][0]["arguments"][key] = value
    return raw


def test_a_list_cannot_fill_a_single_value() -> None:
    with pytest.raises(TemplateError, match="type_mismatch"):
        _template(_with_list(["$input.topic", "x"]))  # prompt is a string


def test_list_items_are_type_checked_against_the_item_schema() -> None:
    raw = {
        "id": "share", "version": 1, "description": "index with sharing", "max_parallel": 1,
        "inputs": {"topic": {"type": "string", "max_length": 50}},
        "nodes": [
            {"id": "idx", "capability": "index_document",
             "arguments": {"artifact_id": "art-" + "a" * 32,
                           "share_with_roles": ["$input.topic"]}},
        ],
        "outputs": {"doc": "$node.idx.result.document_id"},
    }  # fmt: skip
    # A free-text input cannot fill an enum item (a role name).
    with pytest.raises(TemplateError, match="type_mismatch"):
        _template(raw)
    too_many: dict[str, Any] = copy.deepcopy(raw)
    too_many["nodes"][0]["arguments"]["share_with_roles"] = ["employee"] * 4  # maxItems 3
    with pytest.raises(TemplateError, match="type_mismatch"):
        _template(too_many)
