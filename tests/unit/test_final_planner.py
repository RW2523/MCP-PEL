"""Final stabilization: the planner beyond aggregates, thinking per task, measured PCAD figures
and the reviewed fallback planner.

- Document, text and image steps are planned only under their own intent, checked against the
  tool's own closed input schema, and the planner may never set what only the caller controls.
- In ``ask``, a planned job step runs through the step runner (a child grant for that step), its
  result is kept in that tool's shape, and the answer is the tool's own (a document answer keeps
  its grounding verdict).
- Thinking is off for a first plan, on for a replanning round.
- PCAD's latency figures are this Spark's measured p50s; anything unmeasured is labelled.
- The fallback planner is used only when the primary cannot run here.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from pel_core.adapters.lifecycle import AppState, Lease, NotReady
from pel_core.jobs.ask import Ask, LeasedBackend
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job
from pel_core.planner import SCHEMA_STEPS, Intent, Observation, Rejection, planner_view
from pel_core.planner.pcad import LATENCY_BASIS, LATENCY_SECONDS
from pel_core.planner.prompt import planning_request
from pel_core.planner.validate import validate_proposal
from pel_core.registry.artifacts import LIST_ARTIFACTS
from pel_core.registry.documents import ANSWER_FROM_DOCUMENTS, LIST_DOCUMENTS, SEARCH_DOCUMENTS
from pel_core.registry.jobs import ANALYZE_IMAGE, GENERATE_TEXT
from pel_core.schemas import RecipientProfile, TrustedContext

TOOLS = (SEARCH_DOCUMENTS, ANSWER_FROM_DOCUMENTS, LIST_DOCUMENTS, GENERATE_TEXT, ANALYZE_IMAGE,
         LIST_ARTIFACTS)  # fmt: skip
GRANT = SignedGrant(grant_id="xg", key_id="k", body_canonical="{}", signature="s")


def validate(plan: dict[str, Any]) -> Any:
    views = [planner_view(t) for t in TOOLS]
    return validate_proposal(plan, visible={t.name for t in views}, input_models={},
                             input_schemas={t.name: t.input_schema for t in views})  # fmt: skip


def test_the_planner_sees_every_new_tool_without_caller_only_fields() -> None:
    assert {t.name for t in TOOLS} == SCHEMA_STEPS
    for tool in TOOLS:
        properties = planner_view(tool).input_schema.get("properties")
        assert isinstance(properties, dict)
        assert "wait_seconds" not in properties
        assert "idempotency_key" not in properties


def test_document_text_and_image_steps_are_checked_against_their_own_schemas() -> None:
    ok = validate(
        {
            "intent": "document_question",
            "steps": [
                {
                    "capability": "answer_from_documents",
                    "arguments": {"question": "What is the policy?"},
                }
            ],
        }
    )
    assert ok.accepted, ok
    text = validate(
        {
            "intent": "text_task",
            "steps": [{"capability": "generate_text", "arguments": {"prompt": "Rewrite: hello"}}],
        }
    )
    assert text.accepted, text
    for bad, why in (
        ({"intent": "text_task", "steps": [{"capability": "answer_from_documents",
                                            "arguments": {"question": "x"}}]},
         Rejection.INTENT_STEP_MISMATCH),
        ({"intent": "document_question", "steps": [{"capability": "search_documents",
                                                    "arguments": {"query": "x", "sql": "1"}}]},
         Rejection.INVALID_ARGUMENTS),
        ({"intent": "text_task", "steps": [{"capability": "generate_text",
                                            "arguments": {"prompt": "x", "wait_seconds": 20}}]},
         Rejection.INVALID_ARGUMENTS),
        ({"intent": "image_question", "steps": [{"capability": "analyze_image",
                                                 "arguments": {"artifact_id": "../../etc"}}]},
         Rejection.INVALID_ARGUMENTS),
        ({"intent": "document_question", "steps": [{"capability": "delete_document",
                                                    "arguments": {"document_id": "x"}}]},
         Rejection.UNKNOWN_CAPABILITY),
    ):  # fmt: skip
        assert validate(bad).rejection is why, bad


def test_thinking_is_off_for_a_first_plan_and_on_for_a_replan() -> None:
    first = planning_request("How many?", [GENERATE_TEXT])
    again = planning_request("How many?", [GENERATE_TEXT], observations=[
        Observation(capability="generate_text", arguments={}, outcome="TIMEOUT")])  # fmt: skip
    assert first.thinking is False
    assert again.thinking is True
    assert again.max_output_tokens >= 3072


def test_pcad_latencies_are_measured_or_labelled() -> None:
    assert LATENCY_SECONDS["compute_privately"] == pytest.approx(0.0282)
    assert LATENCY_SECONDS["list_capabilities"] == pytest.approx(0.0212)
    assert LATENCY_BASIS == {"list_capabilities": "measured", "compute_privately": "measured",
                             "compare_privately": "estimate"}  # fmt: skip


# --- ask with a planned job step ----------------------------------------------------------------


def _ctx() -> TrustedContext:
    now = datetime.now(UTC)
    return TrustedContext(
        user_id="u", tenant_id="t", roles=frozenset({"employee"}), client_id="c", device_id="d",
        device_enrolled=True, session_id="s", recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now, expires_at=now + timedelta(hours=1), policy_version="pv",
    )  # fmt: skip


ANSWER = {"answer": "The policy allows 10 days.", "grounded": True, "sources": [],
          "citations": []}  # fmt: skip


class Service:
    def visible_capabilities(self, ctx: Any) -> Any:
        return TOOLS

    def would_allow(self, *_: Any) -> bool:
        return True

    def call(self, ctx: Any, name: Any, arguments: Any) -> dict[str, Any]:
        raise AssertionError("a job step must not be called as a direct tool")


class Steps:
    def __init__(self) -> None:
        self.ran: list[tuple[str, dict[str, Any]]] = []

    def adapter_call(self, ctx: Any, parent: Any, capability: str, arguments: dict[str, Any],
                     should_cancel: Any) -> dict[str, Any]:  # fmt: skip
        self.ran.append((capability, arguments))
        return ANSWER


class Lifecycle:
    def has(self, app_id: str) -> bool:
        return False

    def ensure_ready(self, app_id: str, holder: str) -> Lease:
        return Lease(app_id, "lease-1", holder)

    def release(self, lease: Lease) -> None:
        return None

    def adapter(self, app_id: str) -> Any:
        plan = {
            "intent": "document_question",
            "steps": [
                {"capability": "answer_from_documents", "arguments": {"question": "Leave policy?"}}
            ],
        }
        output = {"content": plan, "model_id": "m", "latency_seconds": 0.1}
        return SimpleNamespace(execute=lambda *a, **k: SimpleNamespace(output=output))


def job() -> Job:
    return Job(id="job-" + "a" * 32, tenant_id="t", user_id="u", agent_id=None, client_id="c",
               grant_id=None, request_digest="0" * 64, capability="ask", side_effect="none",
               state=JobState.RUNNING, attempts=1, max_attempts=2, lease_owner="w",
               lease_expires_at=None, not_before=datetime.now(UTC),
               deadline=datetime.now(UTC) + timedelta(minutes=10),
               request={"request": "What is the leave policy?"}, result=None,
               error_code=None)  # fmt: skip


def test_ask_runs_a_planned_document_step_under_the_step_runner_and_keeps_its_answer() -> None:
    ask = Ask(Service(), SimpleNamespace(resolve_job_owner=lambda **k: _ctx()), Lifecycle())  # type: ignore[arg-type]
    steps = Steps()
    ask.steps = steps
    out = ask(job(), lambda: False, GRANT)
    assert steps.ran == [("answer_from_documents", {"question": "Leave policy?"})]
    assert out["intent"] == Intent.DOCUMENT_QUESTION.value
    assert (out["answer"], out["grounded"]) == ("The policy allows 10 days.", True)
    assert out["results"] == [{"capability": "answer_from_documents", "output": ANSWER}]


def test_without_a_step_runner_ask_plans_no_document_step() -> None:
    ask = Ask(Service(), SimpleNamespace(resolve_job_owner=lambda **k: _ctx()), Lifecycle())  # type: ignore[arg-type]
    out = ask(job(), lambda: False, GRANT)
    assert out["rejection"] == Rejection.UNKNOWN_CAPABILITY.value
    assert out["results"] == []


# --- the fallback planner ------------------------------------------------------------------------


class Apps:
    def __init__(self, states: dict[str, AppState], failing: set[str]) -> None:
        self.states, self.failing = states, failing
        self.started: list[str] = []

    def has(self, app_id: str) -> bool:
        return app_id in self.states

    def state(self, app_id: str) -> AppState:
        return self.states[app_id]

    def ensure_ready(self, app_id: str, holder: str) -> Lease:
        self.started.append(app_id)
        if app_id in self.failing:
            raise NotReady("failed")
        return Lease(app_id, "l", holder)


@pytest.mark.parametrize(("states", "failing", "chosen"), [
    ({"vllm-qwen4": AppState.STOPPED, "vllm-qwen36": AppState.STOPPED}, set(), "vllm-qwen4"),
    ({"vllm-qwen4": AppState.FAILED, "vllm-qwen36": AppState.STOPPED}, {"vllm-qwen4"},
     "vllm-qwen36"),
    ({"vllm-qwen4": AppState.STOPPED, "vllm-qwen36": AppState.READY}, set(), "vllm-qwen36"),
])  # fmt: skip
def test_the_fallback_planner_is_used_only_when_the_primary_cannot_run(
    states: dict[str, AppState], failing: set[str], chosen: str
) -> None:
    apps = Apps(states, failing)
    backend = LeasedBackend(apps, "vllm-qwen4", GRANT, lambda: False, "job", fallback="vllm-qwen36")  # type: ignore[arg-type]
    backend._lease()
    assert backend.model_id == chosen


def test_a_busy_primary_defers_instead_of_falling_back() -> None:
    from pel_core.jobs.worker import Deferred

    class Busy(Apps):
        def ensure_ready(self, app_id: str, holder: str) -> Lease:
            raise NotReady("insufficient_resources")

    apps = Busy({"vllm-qwen4": AppState.STOPPED, "vllm-qwen36": AppState.STOPPED}, set())
    backend = LeasedBackend(apps, "vllm-qwen4", GRANT, lambda: False, "job", fallback="vllm-qwen36")  # type: ignore[arg-type]
    with pytest.raises(Deferred):
        backend._lease()


def test_the_thinking_switch_follows_each_request_on_the_wire() -> None:
    import json as _json

    import httpx2

    from pel_core.inference import ChatMessage, StructuredRequest
    from pel_core.inference.openai_compat import OpenAICompatibleBackend

    seen: list[Any] = []

    def reply(request: httpx2.Request) -> httpx2.Response:
        seen.append(_json.loads(request.content)["chat_template_kwargs"])
        message = {"content": _json.dumps({"intent": "out_of_scope", "steps": []})}
        return httpx2.Response(200, json={"choices": [{"message": message}], "usage": {}})

    backend = OpenAICompatibleBackend(
        base_url="http://127.0.0.1:8000/v1", served_model="m",
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        transport=httpx2.MockTransport(reply),
    )  # fmt: skip
    for thinking in (False, True):
        backend.generate_structured(StructuredRequest(
            messages=(ChatMessage(role="user", content="x"),), output_schema={"type": "object"},
            schema_name="plan_proposal", thinking=thinking))  # fmt: skip
    assert seen == [{"enable_thinking": False}, {"enable_thinking": True}]
