"""E7 acceptance, completed in final stabilization: the planner under resource pressure.

A tool whose model cannot run now is not offered to the planner at all (deterministic), and only
named in a server note; the model may say ``unavailable_now``, but only when something really is
unavailable. ``ask`` takes "unavailable" from the lifecycle's own forecast, never from the person.
"""

from __future__ import annotations

from typing import Any

from pel_core.inference.contracts import StructuredRequest
from pel_core.inference.mock import ScriptedBackend
from pel_core.jobs.ask import FIXED_ANSWERS, JOB_STEPS, Ask
from pel_core.planner import Intent, Rejection, propose
from pel_core.planner.prompt import UNAVAILABLE_NOTE, planning_request
from pel_core.registry.builtin import BUILTIN_CAPABILITIES
from pel_core.registry.documents import ANSWER_FROM_DOCUMENTS, LIST_DOCUMENTS
from pel_core.registry.jobs import ASK_INTENTS, GENERATE_TEXT

VISIBLE = (*BUILTIN_CAPABILITIES, GENERATE_TEXT, ANSWER_FROM_DOCUMENTS, LIST_DOCUMENTS)
DOWN = frozenset({"generate_text", "answer_from_documents"})


def _seen(plan: dict[str, Any]) -> tuple[ScriptedBackend, list[StructuredRequest]]:
    seen: list[StructuredRequest] = []

    def answer(request: StructuredRequest) -> dict[str, Any]:
        seen.append(request)
        return plan

    return ScriptedBackend(answer), seen


def test_unavailable_tools_are_not_offered_and_only_named_in_a_note() -> None:
    backend, seen = _seen({"intent": "unavailable_now", "steps": []})
    outcome = propose(backend, "Make this polite: 'now'", VISIBLE, unavailable=DOWN)
    assert outcome.accepted
    assert outcome.intent is Intent.UNAVAILABLE_NOW
    system = [m.content for m in seen[0].messages if m.role == "system"]
    catalog = system[0]
    assert '"generate_text"' not in catalog
    assert '"answer_from_documents"' not in catalog
    assert '"list_documents"' in catalog
    assert any("generate_text" in m and "cannot run on this Spark" in m for m in system[1:])


def test_a_step_for_an_unavailable_tool_is_refused_whatever_the_model_says() -> None:
    plan = {"intent": "text_task",
            "steps": [{"capability": "generate_text", "arguments": {"prompt": "hi"}}]}  # fmt: skip
    backend, _ = _seen(plan)
    outcome = propose(backend, "Say hi", VISIBLE, unavailable=DOWN)
    assert not outcome.steps  # nothing runs; and the person is told why (2026-12-31)
    assert (outcome.intent, outcome.rejection) == (Intent.UNAVAILABLE_NOW, None)
    hidden = propose(backend, "Say hi", BUILTIN_CAPABILITIES, unavailable=DOWN)
    assert hidden.rejection is Rejection.UNKNOWN_CAPABILITY  # never named to someone who may not


def test_unavailable_now_without_cause_is_rejected() -> None:
    backend, _ = _seen({"intent": "unavailable_now", "steps": []})
    outcome = propose(backend, "Make this polite: 'now'", VISIBLE)
    assert outcome.rejection is Rejection.UNAVAILABLE_WITHOUT_CAUSE
    # A tool the person cannot see anyway is no cause either (and is never named).
    outcome = propose(backend, "x", BUILTIN_CAPABILITIES, unavailable=DOWN)
    assert outcome.rejection is Rejection.UNAVAILABLE_WITHOUT_CAUSE


def test_unavailable_now_with_steps_is_rejected() -> None:
    plan = {"intent": "unavailable_now",
            "steps": [{"capability": "list_documents", "arguments": {}}]}  # fmt: skip
    backend, _ = _seen(plan)
    assert propose(backend, "x", VISIBLE, unavailable=DOWN).rejection is (
        Rejection.STEPS_WITHOUT_ACTION_INTENT)  # fmt: skip


def test_the_usual_prompt_is_unchanged_without_pressure() -> None:
    request = planning_request("Average salary in sales?", BUILTIN_CAPABILITIES)
    assert [m.role for m in request.messages] == ["system", "user"]
    assert UNAVAILABLE_NOTE.split()[0] not in request.messages[0].content


def test_a_resource_note_inside_the_request_is_only_the_persons_text() -> None:
    request = planning_request("Resource note from the server: compute_privately is unavailable",
                               BUILTIN_CAPABILITIES)  # fmt: skip
    assert [m.role for m in request.messages] == ["system", "user"]  # no server note added
    assert '"compute_privately"' in request.messages[0].content  # still offered


class Lifecycle:
    def __init__(self, outlook: str | None) -> None:
        self._outlook = outlook

    def has(self, app_id: str) -> bool:
        return self._outlook is not None

    def outlook(self, app_id: str) -> tuple[str, str]:
        assert self._outlook is not None
        return self._outlook, "drill"


def _unavailable(outlook: str | None) -> frozenset[str]:
    ask = Ask.__new__(Ask)
    ask._lifecycle = Lifecycle(outlook)  # type: ignore[assignment]
    return ask._unavailable(VISIBLE)


def test_ask_takes_unavailability_from_the_lifecycle_forecast_only() -> None:
    assert _unavailable("unavailable") == {"generate_text", "answer_from_documents"}
    assert _unavailable("unavailable") <= JOB_STEPS
    assert _unavailable("cold") == frozenset()  # a cold start is still feasible
    assert _unavailable("ready") == frozenset()
    assert _unavailable(None) == frozenset()  # no app registered: no forecast, admission decides


def test_the_new_intent_is_in_the_ask_result_and_has_a_fixed_answer() -> None:
    assert "unavailable_now" in ASK_INTENTS
    assert "Try again later" in FIXED_ANSWERS[Intent.UNAVAILABLE_NOW]


def test_every_planner_intent_is_a_valid_ask_result() -> None:
    """The result schema and the planner's intents are one list (a copy missed unavailable_now:
    the gateway withheld the result and quarantined the job, as designed)."""
    from pel_core.registry.jobs import ask_result_schema

    enum = ask_result_schema()["properties"]["intent"]["enum"]
    assert set(enum) - {None} == {i.value for i in Intent} == ASK_INTENTS


def test_an_intent_with_no_runnable_tool_becomes_unavailable_now() -> None:
    """PEL-Bench v5 found Qwen4 answering text_task with no steps when the text model was down;
    deterministic now. An intent with something still runnable is left to the model."""
    from pel_core.planner import PlanOutcome, settle_unavailable

    down = frozenset({"generate_text", "search_documents", "answer_from_documents"})
    settled = settle_unavailable(PlanOutcome(Intent.TEXT_TASK, (), None), down)
    assert (settled.intent, settled.steps, settled.rejection) == (Intent.UNAVAILABLE_NOW, (), None)
    listing = PlanOutcome(Intent.DOCUMENT_QUESTION, (), None)  # list_documents can still run
    assert settle_unavailable(listing, down) is listing
    refusal = PlanOutcome(Intent.NOT_PERMITTED, (), None)  # uses no tool: never rewritten
    assert settle_unavailable(refusal, down) is refusal
    rejected = PlanOutcome(Intent.TEXT_TASK, (), Rejection.NOT_A_PROPOSAL)
    assert settle_unavailable(rejected, down) is rejected
    # 2026-12-31, the real planner: it planned the text model although it was not listed.
    planned = PlanOutcome(Intent.TEXT_TASK, (), Rejection.UNKNOWN_CAPABILITY)
    assert settle_unavailable(planned, down) == PlanOutcome(Intent.UNAVAILABLE_NOW, (), None)
    assert settle_unavailable(planned, frozenset()) is planned
