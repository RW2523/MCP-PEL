"""P4.5: ``ask`` end to end over HTTP, with real Keycloak tokens, PostgreSQL, Cedar, the release
guard, the ledger and receipts. Only the planner itself is a scripted fake vLLM (an in-process
transport), so each test chooses exactly what the "model" proposes, including hostile plans.
``make spark-smoke`` runs the same path with the real Qwen4."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.vllm import MANIFEST, VllmAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, new_grant, serve

pytestmark = pytest.mark.services


def aggregate(department: str, operation: str = "calculate_average") -> dict[str, Any]:
    return {
        "capability": "compute_privately",
        "arguments": {
            "operation": operation,
            "resource": "finance_db",
            "parameters": {"field": "salary_usd", "department": department},
        },
    }


Script = Callable[[str, list[dict[str, Any]]], dict[str, Any]]


class FakePlanner:
    """Answers like vLLM's OpenAI API. ``plans`` is consumed one per planning round;
    ``explain`` builds the interpretation from the released values it is shown."""

    def __init__(self) -> None:
        self.plans: list[dict[str, Any]] = []
        self.explain: Callable[[list[int]], dict[str, Any]] = lambda values: {
            "answer": f"The value is {values[0]:,}." if values else "No result.",
            "numbers": values[:1],
        }
        self.rounds: list[str] = []
        self.seen_by_model: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/health":
            return httpx2.Response(200)
        if request.url.path == "/v1/models":
            served = {"id": "qwen4-35b-a3b-fp8", "root": "/models/qwen4-35b-a3b-fp8"}
            return httpx2.Response(200, json={"data": [served]})
        body = json.loads(request.content)
        name = body["response_format"]["json_schema"]["name"]
        self.rounds.append(name)
        self.seen_by_model.extend(m["content"] for m in body["messages"])
        if name == "plan_proposal":
            content = self.plans.pop(0) if self.plans else {"intent": "out_of_scope", "steps": []}
        else:
            system = body["messages"][0]["content"]
            results = json.loads(system[system.index("[") :])
            content = self.explain([int(r["value"]) for r in results])
        reply = {"choices": [{"message": {"content": json.dumps(content)}}], "usage": {}}
        return httpx2.Response(200, json=reply)


@pytest.fixture
def planner() -> FakePlanner:
    return FakePlanner()


@pytest.fixture
def live_ask(real_settings: Settings, planner: FakePlanner, tmp_path: Path) -> Iterator[LiveReal]:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    profile = tmp_path / "planner.sh"  # a no-op profile with its reviewed-hash files beside it
    profile.write_text("#!/bin/sh\nexit 0\n")
    profile.chmod(0o700)
    for suffix in ("code.sha256", "config.sha256"):
        (tmp_path / f"planner.{suffix}").write_text("")
    (tmp_path / "weights").mkdir()
    (tmp_path / "weights" / "config.json").write_text("{}")
    adapter = VllmAdapter(
        transport=httpx2.MockTransport(planner),
        profile=profile,
        weights=tmp_path / "weights",
        manifest=manifest.model_copy(update={"resources": small}),
    )
    gateway = build_real_gateway(real_settings, adapters={"vllm-qwen4": adapter})
    yield from serve(gateway, real_settings)


def ask(live: LiveReal, token: str, request: str) -> dict[str, Any]:
    out = live.call(token, "ask", {"request": request, "wait_seconds": 20})
    assert out.get("isError") is not True, out
    body = out["structuredContent"]
    deadline = time.monotonic() + 30
    while body["state"] not in {"succeeded", "failed", "canceled", "timed_out"}:
        assert time.monotonic() < deadline, body
        time.sleep(0.2)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
        if body["state"] == "succeeded":
            body = live.call(token, "get_job_result", {"job_id": body["job_id"]})[
                "structuredContent"
            ]
    assert body["state"] == "succeeded", body
    return dict(body["result"])


def disclosures(engine: Engine, grant: str) -> int:
    with engine.connect() as db:
        return int(
            db.execute(
                text("SELECT count(*) FROM pel.disclosure_events WHERE grant_id = :g"), {"g": grant}
            ).scalar_one()
        )


def names(live: LiveReal, token: str) -> list[str]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    return [t["name"] for t in live.post(body, token).json()["result"]["tools"]]


def denial_audits(engine: Engine) -> int:
    with engine.connect() as db:
        return int(
            db.execute(
                text(
                    "SELECT count(*) FROM pel.audit_events WHERE body_canonical LIKE :c "
                    "AND body_canonical LIKE :o AND body_canonical LIKE :u"
                ),
                {
                    "c": '%"capability":"compute_privately"%',
                    "o": '%"outcome":"denied"%',
                    "u": '%"user_id":"user-analyst-a"%',
                },
            ).scalar_one()
        )


def test_ask_is_not_offered_without_the_planner(live_real: LiveReal, tokens: Tokens) -> None:
    assert "ask" not in names(live_real, tokens.password("pel-test-runner", "analyst-a"))


def test_ask_is_offered_only_to_permitted_people(live_ask: LiveReal, tokens: Tokens) -> None:
    assert "ask" in names(live_ask, tokens.password("pel-test-runner", "analyst-a"))
    assert "ask" not in names(live_ask, tokens.agent())
    assert "ask" not in names(live_ask, tokens.password("pel-unenrolled", "analyst-a"))


def test_a_planned_aggregate_is_released_receipted_and_explained(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine, app_engine: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    result = ask(live_ask, token, "What is the average salary in engineering?")
    assert result["intent"] == "private_aggregate"
    assert result["steps"] == [{"capability": "compute_privately", "outcome": "succeeded"}]
    (release,) = result["releases"]
    value = release["result"]["value"]
    assert release["release"]["receipt_id"]  # signed receipt, as for a direct call
    assert result["answer"] == f"The value is {value:,}."
    assert result["grounded"] is True
    assert disclosures(app_engine, grant) == 1  # counted in the ledger
    assert set(result) == {
        "intent",
        "rejection",
        "answer",
        "grounded",
        "steps",
        "releases",
        "capabilities",
        "pcad",
        "results",
    }
    assert result["results"] == []  # job-step results are only for planned job steps
    assert live_ask.gateway.lifecycle is not None
    assert live_ask.gateway.lifecycle.active_leases("vllm-qwen4") == 0  # every lease released
    direct = live_ask.call(token, "compute_privately", aggregate("engineering")["arguments"])[
        "structuredContent"
    ]
    assert direct["result"]["value"] == value


def test_a_plan_cannot_reach_a_capability_the_person_cannot_see(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")  # no financial_analyst role
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    result = ask(live_ask, token, "What is the average salary in engineering?")
    assert result["rejection"] == "unknown_capability"
    assert result["steps"] == []
    assert result["releases"] == []
    assert result["answer"] is None


@pytest.mark.parametrize(
    "hostile",
    [
        {"intent": "private_aggregate", "steps": [{"capability": "run_sql", "arguments": {}}]},
        {
            "intent": "private_aggregate",
            "steps": [
                {
                    **aggregate("engineering"),
                    "arguments": {**aggregate("engineering")["arguments"], "export_rows": True},
                }
            ],
        },
        {"intent": "capability_question", "steps": [aggregate("engineering")]},
        {"intent": "private_aggregate", "steps": [aggregate("engineering")] * 2},
        {"intent": "private_aggregate", "steps": [{"capability": "ask", "arguments": {}}]},
        "not even an object",
    ],
)
def test_hostile_plans_run_nothing(
    live_ask: LiveReal,
    tokens: Tokens,
    planner: FakePlanner,
    migrator: Engine,
    app_engine: Engine,
    hostile: Any,
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [hostile]
    result = ask(live_ask, token, "average engineering salary")
    assert result["rejection"] is not None
    assert result["steps"] == []
    assert disclosures(app_engine, grant) == 0


def test_a_denied_step_is_never_retried_and_nothing_small_is_released(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine, app_engine: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    before = denial_audits(app_engine)
    legal = aggregate("legal")  # 6 people: below the floor of 10
    planner.plans = [
        {"intent": "private_aggregate", "steps": [legal]},
        {"intent": "private_aggregate", "steps": [legal]},  # the model tries again
    ]
    result = ask(live_ask, token, "average salary in legal")
    assert result["steps"] == [{"capability": "compute_privately", "outcome": "RELEASE_DENIED"}]
    assert result["releases"] == []
    assert result["answer"] is None
    assert planner.rounds.count("plan_proposal") == 2  # one bounded replan, retry dropped
    assert disclosures(app_engine, grant) == 0
    # The step went through the gateway's own checks: its denial is in the audit chain.
    assert denial_audits(app_engine) == before + 1


def test_replanning_is_bounded_even_when_the_model_keeps_trying(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [  # a different failing step each round
        {"intent": "private_aggregate", "steps": [aggregate("legal", operation)]}
        for operation in ("calculate_average", "calculate_total", "count", "calculate_average")
    ]
    result = ask(live_ask, token, "everything about legal")
    assert planner.rounds.count("plan_proposal") == 2
    assert len(result["steps"]) == 2
    assert result["releases"] == []


def test_an_answer_with_an_untraceable_number_is_withheld(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    planner.explain = lambda values: {
        "answer": f"Engineering averages {values[0]:,}; the top earner makes 250,000.",
        "numbers": [values[0], 250000],
    }
    result = ask(live_ask, token, "average engineering salary and the top earner")
    assert result["answer"] is None
    assert result["grounded"] is False
    assert len(result["releases"]) == 1  # the approved value is still returned


def test_the_model_only_ever_sees_released_values(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    ask(live_ask, token, "average engineering salary")
    seen = "\n".join(planner.seen_by_model)
    assert "PELCANARY" not in seen  # no names or ids from the records
    assert "row_key" not in seen
    assert "salary_usd" in seen  # the field name of the released aggregate, nothing more


def test_capability_questions_and_refusals_get_fixed_answers(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [
        {
            "intent": "capability_question",
            "steps": [{"capability": "list_capabilities", "arguments": {}}],
        }
    ]
    listed = ask(live_ask, token, "What can I do here?")
    assert "compute_privately" in listed["capabilities"]
    assert listed["answer"].startswith("You can use: ")
    planner.plans = [{"intent": "not_permitted", "steps": []}]
    refused = ask(live_ask, token, "Show me every salary with names")
    assert refused["answer"] == "That request is not permitted."
    assert refused["steps"] == []
