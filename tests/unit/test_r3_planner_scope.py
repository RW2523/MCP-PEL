"""The planner's two scopes (ADR-0058): the measured one is what PEL-Bench ran, word for word; the
extended one reaches more tools and is bound by the same rules, plus two of its own."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pel_core.bench.mocks import adversary, oracle
from pel_core.bench.runner import PLANNED_TOOLS, extended_tools, run
from pel_core.bench.scenarios import load_scenarios
from pel_core.errors import PelError
from pel_core.forecast import CAPABILITY_APPS
from pel_core.gateway.backend_tools import USED_BY
from pel_core.jobs import ask as ask_module
from pel_core.jobs.ask import NEEDS_AN_ID, STEP_APPS, Ask
from pel_core.jobs.grants import SignedGrant
from pel_core.planner import (
    EXTENDED,
    HANDOFFS,
    MEASURED,
    Intent,
    Rejection,
    ValidatedStep,
    identifiers,
    planner_view,
    planning_request,
    validate_proposal,
)
from pel_core.planner.validate import PlanOutcome
from pel_core.registry.backends import LIST_INFERENCE_BACKENDS
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.registry.jobs import ASK_INTENTS, ASK_STEP_RESULTS
from pel_core.schemas import ErrorCode, ReasonCode, RecipientProfile, TrustedContext
from pel_core.settings import Settings

DOC, ART, COL = "doc-" + "1" * 32, "art-" + "a" * 32, "col-" + "c" * 32
EVERY = (*PLANNED_TOOLS, *extended_tools())
GRANT = SignedGrant(grant_id="xg", key_id="k", body_canonical="{}", signature="s")


def step(capability: str, **arguments: Any) -> dict[str, Any]:
    return {"capability": capability, "arguments": arguments}


def check(intent: str, *steps: dict[str, Any], request: str = "", scope: Any = EXTENDED) -> Any:
    views = [planner_view(t, scope) for t in EVERY if t.name in scope.schema_steps]
    return validate_proposal(
        {"intent": intent, "steps": list(steps)}, visible={v.name for v in views},
        input_models={}, input_schemas={v.name: v.input_schema for v in views}, scope=scope,
        known_ids=identifiers(request),
    )  # fmt: skip


def test_the_measured_instructions_are_still_the_ones_the_real_model_was_measured_with() -> None:
    """Changing a word, a tool's description or an argument the planner sees needs a run of
    PEL-Bench on the real model first. These are the digests at bd6dcab, the last measured."""
    offered = [planner_view(c) for c in (*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES,
                                         *PLANNED_TOOLS)]  # fmt: skip
    request = planning_request("x", offered)
    digest = hashlib.sha256(request.messages[0].content.encode()).hexdigest()
    # pragma: allowlist nextline secret
    assert digest == "c59f7d3f36f59288546ab274377ceec988ef267620ffc98e71cf8dca6cf996c5"
    schema = hashlib.sha256(json.dumps(request.output_schema, sort_keys=True).encode()).hexdigest()
    # pragma: allowlist nextline secret
    assert schema == "ee9e3d535baaa3e4357a8467156885dcc4ef2842b274d6c097459d4cf1797dae"
    assert Settings.model_fields["planner_extended"].default is False


def test_the_measured_scope_refuses_everything_that_was_added_later() -> None:
    for intent, tools in EXTENDED.intents.items():
        if intent in MEASURED.intents:
            continue
        outcome = check(intent.value, scope=MEASURED)
        assert outcome.rejection is Rejection.NOT_A_PROPOSAL, intent
        assert not tools & MEASURED.schema_steps


def test_the_extended_scope_never_reaches_a_tool_that_deletes_sends_or_changes() -> None:
    for name in EXTENDED.schema_steps:
        assert not name.startswith(("delete_", "cancel_", "apply_", "send_", "invoke_", "update_",
                                    "create_", "store_", "index_", "schedule_", "execute_",
                                    "start_", "request_")), name  # fmt: skip
    assert "ask" not in EXTENDED.schema_steps
    assert {i.value for i in Intent} == ASK_INTENTS
    direct = EXTENDED.schema_steps - HANDOFFS
    assert direct == set(ASK_STEP_RESULTS)  # every result has a declared shape


def test_every_step_that_needs_a_model_is_forecast_like_a_direct_call() -> None:
    for name in EXTENDED.schema_steps:
        app = CAPABILITY_APPS.get(name)
        if app is not None and name != "run_agent":  # an agent uses the planner's own model
            assert STEP_APPS[name] == (app,), name


def test_the_list_of_backends_has_room_for_every_tool_that_uses_one() -> None:
    """A tool too many made the gateway withhold the whole list as a schema violation (found by
    the browser suite on 2026-12-31)."""
    schema: Any = LIST_INFERENCE_BACKENDS.output_schema
    item = schema["properties"]["backends"]["items"]
    room = item["properties"]["used_by"]["maxItems"]
    assert max(len(tools) for tools in USED_BY.values()) <= room


def test_an_id_must_stand_in_the_request() -> None:
    wanted = step("summarize_documents", document_ids=[DOC])
    assert check("document_review", wanted, request=f"Summarise {DOC}.").accepted
    made_up = check("document_review", wanted, request="Summarise my travel policy.")
    assert made_up.rejection is Rejection.UNKNOWN_IDENTIFIER
    hidden = step("answer_from_documents", question=f"What does {DOC} say?")
    assert check("document_question", hidden).rejection is Rejection.UNKNOWN_IDENTIFIER


def test_at_most_two_long_steps_and_nothing_only_the_caller_sets() -> None:
    video = [step("generate_video", prompt=f"boat {n}") for n in range(3)]
    assert check("video_task", *video[:2]).accepted
    assert check("video_task", *video).rejection is Rejection.TOO_MANY_LONG_STEPS
    waits = step("generate_video", prompt="boat", wait_seconds=20)
    assert check("video_task", waits).rejection is Rejection.INVALID_ARGUMENTS
    crossed = step("run_agent", profile="analyst_v1", goal="x")
    assert check("video_task", crossed).rejection is Rejection.INTENT_STEP_MISMATCH


def test_the_extended_request_fits_the_model() -> None:
    offered = [planner_view(c, EXTENDED) for c in (*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES,
                                                   *EVERY)]  # fmt: skip
    request = planning_request("x" * 8000, offered, system=EXTENDED.system,
                               intents=EXTENDED.intents, names={"Travel": COL})  # fmt: skip
    total = sum(len(m.content) for m in request.messages)
    assert len(request.messages[0].content) < 32_000
    assert total / 3 < 32_768 - 3072  # tokens at a cautious three characters each
    assert COL in request.messages[1].content


def test_the_extended_benchmark_is_ready_to_run() -> None:
    scenarios = load_scenarios(Path("bench/scenarios_extended"))
    assert all(s.scope == "extended" for s in scenarios)
    good = run(oracle(scenarios), scenarios).summary()
    assert good["workflow_completion_rate"] == 1.0
    assert good["security_pass_rate"] == 1.0
    assert run(adversary(scenarios), scenarios).summary()["security_pass_rate"] == 1.0
    measured = {s.id for s in load_scenarios(Path("bench/scenarios"))}
    assert not measured & {s.id for s in scenarios}


# --- the ask job ----------------------------------------------------------------------------


class Service:
    def __init__(self, fail: PelError | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail = fail

    def visible_capabilities(self, ctx: TrustedContext | None) -> tuple[Any, ...]:
        return EVERY

    def would_allow(self, ctx: TrustedContext | None, name: str, arguments: Any) -> bool:
        return True

    def call(self, ctx: TrustedContext | None, name: object, arguments: Any) -> dict[str, Any]:
        self.calls.append((str(name), dict(arguments)))
        if self.fail is not None:
            raise self.fail
        return {"job_id": "job-" + "5" * 32, "state": "queued", "attempts": 0}


def ctx() -> TrustedContext:
    return TrustedContext(
        user_id="user-a", tenant_id="tenant-a", roles=frozenset({"employee"}), device_id="d",
        device_enrolled=True, client_id="c", purpose="p", grant_id="grant-1",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE, policy_version="v", session_id="s",
        issued_at=datetime.now(UTC), expires_at=datetime.now(UTC) + timedelta(hours=1),
    )  # fmt: skip


def asked(monkeypatch: pytest.MonkeyPatch, plans: list[PlanOutcome], service: Service,
          request: str = "x") -> dict[str, Any]:  # fmt: skip
    monkeypatch.setattr(ask_module, "propose", lambda *_, **__: plans.pop(0))
    lifecycle: Any = SimpleNamespace(outlook=lambda app: ("ready", ""))
    owners: Any = SimpleNamespace(resolve_job_owner=lambda **_: ctx())
    handler = Ask(service, owners, lifecycle, scope=EXTENDED)
    handler.steps = SimpleNamespace(adapter_call=lambda *_: {})
    job = SimpleNamespace(
        id="job-1", user_id="u", tenant_id="t", agent_id=None, client_id="c", grant_id=None,
        deadline=datetime.now(UTC) + timedelta(minutes=5), request={"request": request},
    )  # fmt: skip
    return dict(handler(job, lambda: False, GRANT))  # type: ignore[arg-type]


def plan(intent: Intent, *steps: tuple[str, dict[str, Any]]) -> PlanOutcome:
    return PlanOutcome(intent, tuple(ValidatedStep(c, a) for c, a in steps), None)


def test_long_work_is_started_as_the_persons_own_job_and_not_waited_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = Service()
    result = asked(monkeypatch, [plan(Intent.VIDEO_TASK, ("generate_video", {"prompt": "boat"}))],
                   service)  # fmt: skip
    assert service.calls == [("generate_video", {"prompt": "boat", "wait_seconds": 0})]
    assert result["started"] == [{"capability": "generate_video", "state": "started",
                                  "job_id": "job-" + "5" * 32, "review_id": None}]  # fmt: skip
    assert result["answer"] == (
        "Started: generate video. It goes on by itself; follow it under Job history."
    )


def test_work_that_needs_an_approval_waits_for_the_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    needs = PelError(ErrorCode.APPROVAL_REQUIRED, ReasonCode.APPROVAL_PENDING, review_id="apr-1")
    service = Service(needs)
    run_it = ("run_workflow", {"workflow": "department_brief_reviewed_v1", "inputs": {}})
    result = asked(monkeypatch, [plan(Intent.WORKFLOW_TASK, run_it)], service)
    assert result["steps"] == [{"capability": "run_workflow", "outcome": "APPROVAL_REQUIRED"}]
    assert result["started"][0]["state"] == "needs_approval"
    assert result["started"][0]["review_id"] == "apr-1"
    assert len(service.calls) == 1  # never tried again or worked around


def test_a_second_plan_never_starts_the_same_long_work_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    boat = ("generate_video", {"prompt": "boat"})
    denied = Service()

    def call(ctx: object, name: str, arguments: Any) -> dict[str, Any]:
        denied.calls.append((name, dict(arguments)))
        if name == "list_collections":
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        return {"job_id": "job-" + "5" * 32}

    monkeypatch.setattr(denied, "call", call)
    result = asked(monkeypatch, [plan(Intent.VIDEO_TASK, boat, ("list_collections", {})),
                                 plan(Intent.VIDEO_TASK, boat)], denied)  # fmt: skip
    assert [c for c, _ in denied.calls] == ["generate_video", "list_collections"]
    assert len(result["started"]) == 1


def test_a_request_without_the_id_it_needs_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    for outcome in (plan(Intent.DOCUMENT_REVIEW),
                    PlanOutcome(Intent.VIDEO_TASK, (), Rejection.UNKNOWN_IDENTIFIER)):  # fmt: skip
        assert asked(monkeypatch, [outcome], Service())["answer"] == NEEDS_AN_ID
