"""F1 previews over HTTP (ADR-0033): validate_workflow and preview_execution ask the same checks a
call would and run nothing (no job, no approval request, no model start). Ollama is the workflow
tests' fake."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import Engine, text

from tests.services.conftest import LiveReal, Tokens
from tests.services.test_p6_workflows import live_flow, ollama  # noqa: F401 (fixtures)

pytestmark = pytest.mark.services
INPUTS = {"department": "engineering", "topic": "hotel limit"}


def tool(live: LiveReal, token: str, name: str, arguments: Any) -> dict[str, Any]:
    result = live.call(token, name, arguments)
    assert not result.get("isError"), result
    return dict(result["structuredContent"])


def counts(engine: Engine) -> tuple[int, int]:
    with engine.connect() as db:
        jobs = db.execute(text("SELECT count(*) FROM pel.jobs")).scalar_one()
        approvals = db.execute(text("SELECT count(*) FROM pel.approvals")).scalar_one()
    return int(jobs), int(approvals)


def test_a_valid_workflow_checks_out_and_nothing_runs(
    live_flow: LiveReal,  # noqa: F811
    tokens: Tokens,
    app_engine: Engine,
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    before = counts(app_engine)
    checked = tool(live_flow, token, "validate_workflow",
                   {"workflow": "department_brief_v1", "inputs": INPUTS})  # fmt: skip
    assert checked["valid"] is True, checked
    assert checked["problems"] == []
    assert checked["approval"] == "not_needed"
    steps = {s["node"]: s for s in checked["steps"]}
    assert steps["average"]["permitted"] is True
    assert steps["brief"]["application"] in {"cold", "ready"}
    assert steps["brief"]["fallback"] == "brief_fixed"
    assert steps["brief_fixed"]["permitted"] is None  # a reviewed internal step, not a tool
    gated = tool(live_flow, token, "validate_workflow",
                 {"workflow": "department_brief_reviewed_v1", "inputs": INPUTS})  # fmt: skip
    assert gated["approval"] == "needed"
    assert counts(app_engine) == before  # no job and no approval request


def test_bad_inputs_and_unpermitted_steps_are_named(
    live_flow: LiveReal,  # noqa: F811
    tokens: Tokens,
) -> None:
    analyst = tokens.password("pel-test-runner", "analyst-a")
    bad = tool(live_flow, analyst, "validate_workflow",
               {"workflow": "department_brief_v1", "inputs": {"department": "marketing"}})  # fmt: skip
    assert bad["valid"] is False
    assert {(p["code"], p["input"]) for p in bad["problems"]} == {
        ("missing_input", "topic"), ("input_not_allowed", "department"),
    }  # fmt: skip
    employee = tokens.password("pel-test-runner", "employee-a")
    theirs = tool(live_flow, employee, "validate_workflow",
                  {"workflow": "department_brief_v1", "inputs": INPUTS})  # fmt: skip
    assert theirs["valid"] is False
    assert {"code": "step_not_permitted", "node": "average", "input": None} in theirs["problems"]


def test_preview_says_what_a_call_would_do_without_doing_it(
    live_flow: LiveReal,  # noqa: F811
    tokens: Tokens,
    app_engine: Engine,
) -> None:
    analyst = tokens.password("pel-test-runner", "analyst-a")
    before = counts(app_engine)
    aggregate = tool(live_flow, analyst, "preview_execution", {
        "tool": "compute_privately",
        "arguments_json": json.dumps({"operation": "calculate_average", "resource": "finance_db",
                                      "parameters": {"field": "salary_usd",
                                                     "department": "engineering"}}),
    })  # fmt: skip
    assert aggregate["permitted"] is True
    assert (aggregate["side_effect"], aggregate["arguments_valid"]) == ("none", True)
    assert aggregate["runs_as_job"] is False
    assert aggregate["release_formats"] == ["aggregate"]
    text_job = tool(live_flow, analyst, "preview_execution", {
        "tool": "generate_text", "arguments_json": json.dumps({"prompt": "Hi", "max_tokens": 8}),
    })  # fmt: skip
    assert (text_job["runs_as_job"], text_job["side_effect"]) == (True, "private_write")
    assert text_job["advice"] in {"run_now", "expect_wait", "expect_cold_start"}
    wrong = tool(live_flow, analyst, "preview_execution",
                 {"tool": "generate_text", "arguments_json": json.dumps({"prompt": 5})})  # fmt: skip
    assert wrong["arguments_valid"] is False
    gated = tool(live_flow, analyst, "preview_execution", {
        "tool": "run_workflow",
        "arguments_json": json.dumps({"workflow": "department_brief_reviewed_v1",
                                      "inputs": INPUTS}),
    })  # fmt: skip
    assert gated["approval"] == "needed"
    assert counts(app_engine) == before


def test_a_hidden_tool_previews_like_a_missing_one(
    live_flow: LiveReal,  # noqa: F811
    tokens: Tokens,
) -> None:
    employee = tokens.password("pel-test-runner", "employee-a")
    hidden = tool(live_flow, employee, "preview_execution", {"tool": "compute_privately"})
    missing = tool(live_flow, employee, "preview_execution", {"tool": "no_such_tool"})
    assert hidden["permitted"] is False
    assert {k: v for k, v in hidden.items() if k != "tool"} == {
        k: v for k, v in missing.items() if k != "tool"
    }
