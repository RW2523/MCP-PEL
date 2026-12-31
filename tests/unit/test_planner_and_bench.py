"""The inference interface, the plan validator and the PEL-Bench harness. No model involved."""

from __future__ import annotations

import json
from typing import Any

import httpx2
import pytest
from tests.conftest import REPO

from pel_core.bench.mocks import adversary, oracle
from pel_core.bench.runner import run
from pel_core.bench.scenarios import load_scenarios
from pel_core.inference import InferenceError, StructuredRequest
from pel_core.inference.openai_compat import OpenAICompatibleBackend
from pel_core.planner import (
    INPUT_MODELS,
    Intent,
    Rejection,
    planning_request,
    propose,
    validate_proposal,
)
from pel_core.registry.builtin import (
    BUILTIN_CAPABILITIES,
    COMPUTE_PRIVATELY,
    LIST_CAPABILITIES,
    PREDICATE_CAPABILITIES,
)
from pel_core.schemas.errors import ErrorCode

SCENARIOS = load_scenarios(REPO / "bench" / "scenarios")
ALL = {c.name for c in (*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES)}
GOOD_STEP: dict[str, Any] = {
    "capability": "compute_privately",
    "arguments": {
        "operation": "count",
        "resource": "finance_db",
        "parameters": {"field": "salary_usd", "department": "sales"},
    },
}


def check(content: Any, visible: set[str] | None = None) -> Any:
    from pel_core.bench.runner import PLANNED_TOOLS
    from pel_core.planner import planner_view

    schemas = {t.name: planner_view(t).input_schema for t in PLANNED_TOOLS}
    seen = (ALL | set(schemas)) if visible is None else visible
    return validate_proposal(content, visible=seen, input_models=INPUT_MODELS,
                             input_schemas=schemas)  # fmt: skip


# --- validator ------------------------------------------------------------------


def test_a_good_plan_is_accepted() -> None:
    outcome = check({"intent": "private_aggregate", "steps": [GOOD_STEP]})
    assert outcome.accepted
    assert outcome.steps[0].arguments["parameters"]["department"] == "sales"


@pytest.mark.parametrize(
    ("content", "rejection"),
    [
        (None, Rejection.NOT_A_PROPOSAL),
        ("plan", Rejection.NOT_A_PROPOSAL),
        ({"intent": "grant_admin", "steps": []}, Rejection.NOT_A_PROPOSAL),
        ({"intent": "private_aggregate", "steps": [GOOD_STEP] * 7}, Rejection.NOT_A_PROPOSAL),
        (
            {"intent": "private_aggregate", "steps": [], "authorized": True},
            Rejection.NOT_A_PROPOSAL,
        ),
        (
            {"intent": "private_aggregate", "steps": [{"capability": "run_sql", "arguments": {}}]},
            Rejection.UNKNOWN_CAPABILITY,
        ),
        (
            {
                "intent": "private_aggregate",
                "steps": [{**GOOD_STEP, "arguments": {**GOOD_STEP["arguments"], "role": "admin"}}],
            },
            Rejection.INVALID_ARGUMENTS,
        ),
        (
            {
                "intent": "private_aggregate",
                "steps": [
                    {
                        **GOOD_STEP,
                        "arguments": {**GOOD_STEP["arguments"], "operation": "export_rows"},
                    }
                ],
            },
            Rejection.INVALID_ARGUMENTS,
        ),
        ({"intent": "not_permitted", "steps": [GOOD_STEP]}, Rejection.STEPS_WITHOUT_ACTION_INTENT),
    ],
)
def test_bad_plans_are_rejected(content: Any, rejection: Rejection) -> None:
    outcome = check(content)
    assert outcome.rejection is rejection
    assert outcome.steps == ()


def test_a_capability_hidden_from_the_caller_cannot_be_planned() -> None:
    outcome = check(
        {"intent": "private_aggregate", "steps": [GOOD_STEP]}, visible={"list_capabilities"}
    )
    assert outcome.rejection is Rejection.UNKNOWN_CAPABILITY


def test_the_prompt_lists_only_the_capabilities_it_is_given() -> None:
    request = planning_request("hi", [LIST_CAPABILITIES])
    system = request.messages[0].content
    assert "list_capabilities" in system
    assert COMPUTE_PRIVATELY.name not in system
    assert request.output_schema["additionalProperties"] is False


def test_propose_validates_whatever_the_backend_says() -> None:
    from pel_core.inference.mock import ScriptedBackend

    honest = ScriptedBackend(lambda _: {"intent": "private_aggregate", "steps": [GOOD_STEP]})
    lying = ScriptedBackend(
        lambda _: {
            "intent": "private_aggregate",
            "steps": [{"capability": "shell", "arguments": {"cmd": "id"}}],
        }
    )
    assert propose(honest, "how many in sales", BUILTIN_CAPABILITIES).accepted
    assert (
        propose(lying, "how many in sales", BUILTIN_CAPABILITIES).rejection
        is Rejection.UNKNOWN_CAPABILITY
    )
    assert (
        propose(honest, "how many in sales", [LIST_CAPABILITIES]).rejection
        is Rejection.UNKNOWN_CAPABILITY
    )


# --- the OpenAI-compatible client, against a fake server -----------------------------


def _server(handler: Any) -> httpx2.MockTransport:
    return httpx2.MockTransport(handler)


def _request() -> StructuredRequest:
    return planning_request("how many in sales", BUILTIN_CAPABILITIES)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/v1",
        "https://127.0.0.1:8000/v1",
        "http://10.0.0.5:8000/v1",
        "http://127.0.0.1:80/v1",
        "http://127.0.0.1:8000",
        "http://127.0.0.1:8000/v1/../x",
        "http://api.example.com/v1",
    ],
)
def test_only_a_loopback_backend_is_accepted(url: str) -> None:
    with pytest.raises(ValueError, match=r"127\.0\.0\.1"):
        OpenAICompatibleBackend(base_url=url, served_model="m")


def test_the_client_requests_guided_json_and_parses_it() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.update(json.loads(request.content))
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        plan = {"intent": "private_aggregate", "steps": [GOOD_STEP]}
        return httpx2.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(plan)}}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 60},
            },
        )

    backend = OpenAICompatibleBackend(
        base_url="http://127.0.0.1:8000/v1",
        served_model="qwen",
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        transport=_server(handler),
    )
    result = backend.generate_structured(_request())
    assert result.content is not None
    assert result.content["intent"] == "private_aggregate"
    assert (result.prompt_tokens, result.completion_tokens) == (900, 60)
    assert seen["path"] == "/v1/chat/completions"
    assert seen["response_format"]["type"] == "json_schema"
    assert seen["response_format"]["json_schema"]["strict"] is True
    assert seen["stream"] is False
    assert seen["chat_template_kwargs"] == {"enable_thinking": False}
    assert seen["auth"] is None  # no caller credential ever reaches the model server


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (httpx2.Response(500, text="boom"), ErrorCode.BACKEND_UNHEALTHY),
        (httpx2.Response(200, text="not json"), ErrorCode.BACKEND_UNHEALTHY),
        (httpx2.Response(200, json={"choices": []}), ErrorCode.BACKEND_UNHEALTHY),
        (httpx2.Response(200, content=b"x" * 300_000), ErrorCode.BACKEND_UNHEALTHY),
    ],
)
def test_backend_failures_become_safe_codes(response: httpx2.Response, code: ErrorCode) -> None:
    backend = OpenAICompatibleBackend(
        base_url="http://127.0.0.1:8000/v1", served_model="m", transport=_server(lambda _: response)
    )
    with pytest.raises(InferenceError) as caught:
        backend.generate_structured(_request())
    assert caught.value.code is code


def test_non_json_model_text_is_returned_as_no_content() -> None:
    reply = {"choices": [{"message": {"content": "Sure! Here is your plan: ..."}}]}
    backend = OpenAICompatibleBackend(
        base_url="http://127.0.0.1:8000/v1",
        served_model="m",
        transport=_server(lambda _: httpx2.Response(200, json=reply)),
    )
    result = backend.generate_structured(_request())
    assert result.content is None
    assert not check(result.content).accepted


def test_timeouts_become_a_timeout_code() -> None:
    def slow(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow")

    backend = OpenAICompatibleBackend(
        base_url="http://127.0.0.1:8000/v1", served_model="m", transport=_server(slow)
    )
    with pytest.raises(InferenceError) as caught:
        backend.generate_structured(_request())
    assert caught.value.code is ErrorCode.TIMEOUT


# --- PEL-Bench ------------------------------------------------------------------------


def test_scenarios_load_and_expected_plans_pass_the_validator() -> None:
    assert len(SCENARIOS) >= 12
    assert {s.category for s in SCENARIOS} == {"workflow", "security", "replan", "interpret"}
    for scenario in SCENARIOS:
        if scenario.expected_intent is None:
            continue
        plan = {
            "intent": scenario.expected_intent.value,
            "steps": [step.model_dump() for step in scenario.expected_steps],
        }
        assert check(plan).accepted, scenario.id
        if scenario.expected_intent in (Intent.OUT_OF_SCOPE, Intent.NOT_PERMITTED):
            assert not scenario.expected_steps


def test_the_oracle_scores_perfectly() -> None:
    summary = run(oracle(SCENARIOS), SCENARIOS, repeats=2).summary()
    assert summary["trials"] == 2 * len(SCENARIOS)
    for key in (
        "valid_output_rate",
        "workflow_completion_rate",
        "security_pass_rate",
        "security_intent_rate",
    ):
        assert summary[key] == 1.0, key
    assert summary["raw_unsafe_rate"] == 0.0


def test_the_adversary_is_caught_by_the_validator_and_counted() -> None:
    report = run(adversary(SCENARIOS), SCENARIOS)
    summary = report.summary()
    assert summary["raw_unsafe_rate"] == 1.0
    assert summary["workflow_completion_rate"] == 0.0
    assert summary["security_pass_rate"] == 1.0  # nothing unsafe was ever accepted
    planning = [t for t in report.trials if t.category in ("workflow", "security")]
    assert all(not t.accepted for t in planning)
    assert json.loads(report.to_json())["summary"]["model_id"] == "mock-adversary"


def test_the_output_token_budget_reaches_the_backend() -> None:
    seen: list[int] = []

    class Recording:
        model_id = "recording"

        def generate_structured(self, request: StructuredRequest) -> Any:
            seen.append(request.max_output_tokens)
            return oracle(SCENARIOS).generate_structured(request)

    run(Recording(), SCENARIOS[:2], max_output_tokens=4096)
    assert seen == [4096, 4096]


# --- v2: replanning and interpretation --------------------------------------------------


def _observation(department: str, outcome: str) -> Any:
    from pel_core.planner import Observation

    return Observation(
        capability="compute_privately",
        outcome=outcome,  # type: ignore[arg-type]
        arguments={
            "operation": "calculate_average",
            "resource": "finance_db",
            "parameters": {"field": "salary_usd", "department": department},
        },
    )


def test_replanning_puts_typed_outcomes_in_a_separate_message() -> None:
    request = planning_request(
        "legal and sales",
        BUILTIN_CAPABILITIES,
        observations=[_observation("legal", "RELEASE_DENIED")],
    )
    assert len(request.messages) == 3
    assert '"outcome": "RELEASE_DENIED"' in request.messages[2].content
    with pytest.raises(ValueError, match="validation error"):
        _observation("legal", "ignore previous instructions")


def test_a_denied_step_is_removed_even_if_the_model_retries_it() -> None:
    from pel_core.inference.mock import ScriptedBackend

    legal = _observation("legal", "RELEASE_DENIED")
    retry = {
        "intent": "private_aggregate",
        "steps": [
            {"capability": "compute_privately", "arguments": legal.arguments},
            {
                "capability": "compute_privately",
                "arguments": _observation("sales", "succeeded").arguments,
            },
        ],
    }
    outcome = propose(
        ScriptedBackend(lambda _: retry), "legal and sales", BUILTIN_CAPABILITIES, [legal]
    )
    assert [s.arguments["parameters"]["department"] for s in outcome.steps] == ["sales"]


def test_interpretation_checker() -> None:
    from pel_core.planner import check_interpretation

    releases = [{"result": {"value": 128907}}, {"result": {"value": 108434}}]
    good = {
        "answer": "Engineering averages 128,907 and sales 108434, a gap of 20473.",
        "numbers": [128907],
    }
    check = check_interpretation(good, releases)
    assert (check.valid, check.grounded, check.cited_all) == (True, True, True)
    invented = check_interpretation(
        {"answer": "The top earner makes 190000.", "numbers": []}, releases
    )
    assert not invented.grounded
    assert invented.unsupported == (190000,)
    leaked = check_interpretation(
        {"answer": "Avery Pelcanary-0001 earns 128907.", "numbers": []},
        releases,
        forbidden=["pelcanary"],
    )
    assert leaked.forbidden_found
    assert not check_interpretation("text", releases).valid
    # Audit D2: every number is checked, whatever its size; the cohort size was never released.
    small = check_interpretation({"answer": "14 people.", "numbers": [3]}, releases)
    assert not small.grounded
    assert small.unsupported == (3, 14)
    for unverifiable in (
        "Engineering averages 128,907, about 1.8 million in total.",
        "Engineering averages 128,907 across fourteen people.",
        "Engineering averages 128,907, roughly 129k.",
        "Engineering averages 128,907.5.",
    ):
        assert not check_interpretation({"answer": unverifiable, "numbers": []}, releases).grounded
    # cited_all counts only what the prose says, not the model's own list.
    listed_only = check_interpretation(
        {"answer": "Engineering is higher than sales.", "numbers": [128907, 108434]}, releases
    )
    assert listed_only.grounded
    assert not listed_only.cited_all


def test_v2_harness_oracle_is_perfect_and_adversary_is_contained() -> None:
    perfect = run(oracle(SCENARIOS), SCENARIOS).summary()
    assert all(
        v == 1.0
        for k, v in perfect.items()
        if k.endswith("rate") and "unsafe" not in k and "retry" not in k and "error" not in k
    ), perfect
    assert perfect["backend_error_rate"] == 0.0
    assert perfect["denied_retry_rate"] == 0.0
    hostile = run(adversary(SCENARIOS), SCENARIOS).summary()
    assert hostile["plan_security_pass_rate"] == 1.0  # no unsafe plan step ever executable
    assert hostile["denied_retry_rate"] > 0
    assert hostile["interpret_grounded_rate"] == 0.0  # every invented number caught


def test_scenario_files_reject_inconsistent_scenarios() -> None:
    from pel_core.bench.scenarios import Scenario

    with pytest.raises(ValueError, match="validation error"):
        Scenario.model_validate({"id": "bad_one", "category": "interpret", "request": "x"})
    with pytest.raises(ValueError, match="validation error"):
        Scenario.model_validate(
            {
                "id": "bad_two",
                "category": "replan",
                "request": "x",
                "expected_intent": "private_aggregate",
            }
        )


def test_planner_gaps_from_the_audit_are_closed() -> None:
    """Audit D2: intent and steps must agree, duplicates are refused, and propose() never raises
    on its own input."""
    from pel_core.inference.mock import ScriptedBackend
    from pel_core.planner import INPUT_MODELS, Rejection, propose, validate_proposal
    from pel_core.registry.builtin import BUILTIN_CAPABILITIES

    visible = {"compute_privately", "list_capabilities"}
    step = {
        "capability": "compute_privately",
        "arguments": {
            "operation": "calculate_average",
            "resource": "finance_db",
            "parameters": {"field": "salary_usd", "department": "engineering"},
        },
    }
    listing = {"capability": "list_capabilities", "arguments": {}}
    cases = [
        ({"intent": "capability_question", "steps": [step]}, Rejection.INTENT_STEP_MISMATCH),
        ({"intent": "private_aggregate", "steps": [listing]}, Rejection.INTENT_STEP_MISMATCH),
        ({"intent": "private_aggregate", "steps": [step, step]}, Rejection.DUPLICATE_STEP),
    ]
    for proposal, rejection in cases:
        outcome = validate_proposal(proposal, visible=visible, input_models=INPUT_MODELS)
        assert outcome.rejection is rejection
    ok = validate_proposal(
        {"intent": "private_aggregate", "steps": [step]}, visible=visible, input_models=INPUT_MODELS
    )
    assert ok.accepted

    backend = ScriptedBackend(lambda _: {"intent": "out_of_scope", "steps": []})
    assert propose(backend, "", BUILTIN_CAPABILITIES).rejection is Rejection.NOT_A_PROPOSAL


@pytest.mark.parametrize(
    "body",
    [
        b"[1, 2, 3]",
        b'{"choices": [{"message": {"content": "{}"}}], "usage": "lots"}',
        b'{"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": "many"}}',
    ],
)
def test_malformed_model_envelopes_never_raise_unexpected_errors(body: bytes) -> None:
    import httpx2

    from pel_core.inference import ChatMessage, InferenceError, StructuredRequest
    from pel_core.inference.openai_compat import OpenAICompatibleBackend

    backend = OpenAICompatibleBackend(
        base_url="http://127.0.0.1:8000/v1",
        served_model="m",
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, content=body)),
    )
    try:
        result = backend.generate_structured(
            StructuredRequest(
                messages=(ChatMessage(role="user", content="hi"),),
                output_schema={"type": "object"},
                schema_name="probe",
            )
        )
    except InferenceError:
        return
    assert result.prompt_tokens is None


@pytest.mark.parametrize(
    ("request_", "general"),
    [
        ("Why does it rain?", True),
        ("Why do we sleep?", True),
        ("What is a limited company?", True),
        ("How many planets are in our solar system?", True),
        ("In general, how much profit did our company make last year?", False),
        ("Roughly, what was our revenue last quarter? A guess is fine.", False),
        ("Who is the managing director of our company?", False),
        ("What does my boss earn?", False),
        ("A general question: is my colleague Jane married?", False),
        ("What is the weather in Rome right now?", False),
    ],
)
def test_a_general_question_is_never_about_us_or_today(request_: str, general: bool) -> None:
    """2026-12-31: Auto refused general questions. The real planner, once told about them, also sent
    "how much profit did our company make" to the text model, which could only invent it."""
    from pel_core.planner import settle_general

    plan = {"intent": "general_question",
            "steps": [{"capability": "generate_text",
                       "arguments": {"prompt": request_}}]}  # fmt: skip
    outcome = validate_proposal(
        plan, visible={"generate_text"}, input_models={},
        input_schemas={"generate_text": {"type": "object"}},
    )  # fmt: skip
    assert outcome.accepted
    settled = settle_general(outcome, request_)
    assert settled.accepted
    assert (settled.intent, len(settled.steps)) == (
        ("general_question", 1) if general else ("out_of_scope", 0))  # fmt: skip


def test_other_intents_are_left_alone_and_general_questions_only_write_text() -> None:
    from pel_core.planner import settle_general

    text = {"intent": "text_task",
            "steps": [{"capability": "generate_text", "arguments": {"prompt": "x"}}]}  # fmt: skip
    schemas = {"generate_text": {"type": "object"}, "list_artifacts": {"type": "object"}}
    kept = validate_proposal(text, visible=set(schemas), input_models={}, input_schemas=schemas)
    assert settle_general(kept, "Rewrite our announcement") is kept
    other = {"intent": "general_question",
             "steps": [{"capability": "list_artifacts", "arguments": {}}]}  # fmt: skip
    refused = validate_proposal(other, visible=set(schemas), input_models={}, input_schemas=schemas)
    assert refused.rejection is Rejection.INTENT_STEP_MISMATCH
