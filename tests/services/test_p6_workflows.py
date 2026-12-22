"""P6.1: run_workflow end to end over HTTP with real tokens, PostgreSQL, Qdrant, the release guard,
the ledger and receipts. Ollama is a fake (word-overlap embeddings, scripted text)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.cli import revoke_grant
from pel_core.gateway.app import build_real_gateway
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.vector import QdrantStore
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_p5_documents import LOCK, OTHER_TENANT, TRAVEL, FakeOllama, index

pytestmark = pytest.mark.services


class Ollama(FakeOllama):
    """The document tests' fake, plus a broken or held text model when a test asks."""

    def __init__(self) -> None:
        super().__init__()
        self.broken = False
        self.hold = threading.Event()
        self.hold.set()
        self.generating = threading.Event()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/chat":
            if self.broken:
                return httpx2.Response(500)
            self.generating.set()
            self.hold.wait(timeout=30)
        return super().__call__(request)


@pytest.fixture
def ollama() -> Ollama:
    return Ollama()


@pytest.fixture
def live_flow(
    real_settings: Settings, ollama: Ollama, scratch_collection: str
) -> Iterator[LiveReal]:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(ollama), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    vectors = QdrantStore(
        api_key=read_secret(real_settings.secrets_dir, "qdrant_api_key"),
        collection=scratch_collection,
    )
    gateway = build_real_gateway(real_settings, adapters={"ollama": adapter}, vectors=vectors)
    yield from serve(gateway, real_settings)


def average(live: LiveReal, token: str, department: str = "engineering") -> int:
    reply = live.call(token, "compute_privately", {
        "operation": "calculate_average", "resource": "finance_db",
        "parameters": {"field": "salary_usd", "department": department}})  # fmt: skip
    return int(reply["structuredContent"]["result"]["value"])


def run(live: LiveReal, token: str, department: str, topic: str) -> dict[str, Any]:
    body = live.call(token, "run_workflow", {
        "workflow": "department_brief_v1",
        "inputs": {"department": department, "topic": topic}})["structuredContent"]  # fmt: skip
    deadline = time.monotonic() + 40
    while body.get("state") not in {"succeeded", "failed", "canceled"}:
        assert "code" not in body, body
        assert time.monotonic() < deadline, body
        time.sleep(0.2)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    if body["state"] == "succeeded" and "result" not in body:
        body = live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return dict(body)


def steps(engine: Engine, capability: str, outcome: str) -> int:
    with engine.connect() as db:
        return int(db.execute(text(
            "SELECT count(*) FROM pel.audit_events WHERE body_canonical LIKE :c "
            "AND body_canonical LIKE :o"),
            {"c": f'%"capability":"{capability}"%', "o": f'%"outcome":"{outcome}"%'},
        ).scalar_one())  # fmt: skip


def test_a_three_capability_workflow_end_to_end(
    live_flow: LiveReal, tokens: Tokens, ollama: Ollama, migrator: Engine, app_engine: Engine
) -> None:
    """G06: compute_privately + search_documents + generate_text, each authorized on its own."""
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    travel = index(live_flow, token, TRAVEL)
    value = average(live_flow, token)
    ollama.answer = f"Engineering averages {value} USD. Hotels are capped at 180 euros a night."
    before = steps(app_engine, "generate_text", "allowed")
    body = run(live_flow, token, "engineering", "hotel limit per night")
    assert body["state"] == "succeeded", body
    result = body["result"]
    assert result["outputs"] == {"brief": ollama.answer, "average": value}
    assert result["label"] == "L2"
    assert result["fallbacks_used"] == []
    by_node = {e["node"]: e for e in result["lineage"]}
    assert set(by_node) == {"average", "policy", "brief"}
    assert by_node["average"]["receipt_id"]  # released through the guard, with a receipt
    assert by_node["average"]["label"] == "L1"
    assert travel in by_node["policy"]["document_ids"]
    assert by_node["brief"]["label"] == "L2"  # inherits the most restrictive input
    assert len(result["digest"]) == 64
    assert steps(app_engine, "generate_text", "allowed") == before + 1
    prompt = ollama.prompts[-1]
    assert str(value) in prompt  # only released facts reached it
    assert "180 euros" in prompt


def test_an_unavailable_text_model_uses_the_fixed_brief(
    live_flow: LiveReal, tokens: Tokens, ollama: Ollama, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    index(live_flow, token, TRAVEL)
    ollama.broken = True
    body = run(live_flow, token, "engineering", "hotel limit")
    assert body["state"] == "succeeded", body
    result = body["result"]
    assert result["fallbacks_used"] == ["brief"]
    assert result["outputs"]["brief"].startswith("Average salary in engineering: ")
    assert {e["capability"] for e in result["lineage"]} <= {
        "compute_privately",
        "search_documents",
        "generate_text",
        "format_text",
    }  # no capability outside the template


def test_an_ungrounded_brief_is_replaced_by_the_fixed_one(
    live_flow: LiveReal, tokens: Tokens, ollama: Ollama, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    index(live_flow, token, TRAVEL)
    ollama.answer = "Engineering averages 999999 USD."  # not a released value
    body = run(live_flow, token, "engineering", "hotel limit")
    assert body["result"]["fallbacks_used"] == ["brief"]
    assert "999999" not in json.dumps(body)


def test_a_denied_step_stops_the_workflow_without_fallback(
    live_flow: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")  # may search, may not compute
    body = run(live_flow, token, "engineering", "hotel limit")
    assert (body["state"], body.get("error_code")) == ("failed", "workflow_step_denied")
    assert "result" not in body


def test_revoking_the_grant_mid_run_stops_the_rest(
    live_flow: LiveReal, tokens: Tokens, ollama: Ollama, migrator: Engine, app_engine: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    index(live_flow, token, TRAVEL)
    ollama.answer = "Hotels are capped at 180 euros."
    ollama.hold.clear()  # the brief waits
    body = live_flow.call(token, "run_workflow", {
        "workflow": "department_brief_v1",
        "inputs": {"department": "engineering", "topic": "hotel limit"},
        "wait_seconds": 0})["structuredContent"]  # fmt: skip
    assert ollama.generating.wait(timeout=20)  # the brief node has started
    try:
        assert revoke_grant(migrator, grant)
        time.sleep(7)  # the worker re-checks every 5 s
    finally:
        ollama.hold.set()
        new_grant(migrator, "user-analyst-a")
    deadline = time.monotonic() + 30
    while True:
        state = live_flow.call(token, "get_job_status", {"job_id": body["job_id"]})[
            "structuredContent"]["state"]  # fmt: skip
        if state in {"succeeded", "failed", "canceled"}:
            break
        assert time.monotonic() < deadline
        time.sleep(0.2)
    assert state == "failed"
    with app_engine.connect() as db:
        row = db.execute(text("SELECT error_code, result FROM pel.jobs WHERE id = :j"),
                         {"j": body["job_id"]}).one()  # fmt: skip
    assert row.error_code == "not_authorized"
    assert row.result is None


def test_another_tenants_documents_never_enter_the_brief(
    live_flow: LiveReal, tokens: Tokens, ollama: Ollama, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-b")
    a = tokens.password("pel-test-runner", "analyst-a")
    b = tokens.password("pel-test-runner-b", "analyst-b")
    mine = index(live_flow, a, TRAVEL)
    theirs = index(live_flow, b, OTHER_TENANT)
    ollama.answer = "The hotel limit is 250."
    body = run(live_flow, b, "engineering", "hotel limit per night")
    assert body["state"] == "succeeded", body
    policy = next(e for e in body["result"]["lineage"] if e["node"] == "policy")
    assert policy["document_ids"] == [theirs]
    assert mine not in json.dumps(body)


def test_listing_and_input_checks(live_flow: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    listed = live_flow.call(token, "list_workflows", {})["structuredContent"]["workflows"]
    assert [w["workflow"] for w in listed] == [
        "department_brief_reviewed_v1",
        "department_brief_v1",
        "review_presentation_v1",
    ]
    briefs = [w for w in listed if w["workflow"].startswith("department_brief")]
    assert all(w["inputs"] == ["department", "topic"] for w in briefs)
    review = next(w for w in listed if w["workflow"] == "review_presentation_v1")
    assert review["inputs"] == ["audience", "deck", "focus"]
    for arguments in (
        {"workflow": "ghost_v1", "inputs": {"department": "sales", "topic": "x"}},
        {"workflow": "department_brief_v1", "inputs": {"department": "hr", "topic": "x"}},
        {"workflow": "department_brief_v1", "inputs": {"department": "sales"}},
        {
            "workflow": "department_brief_v1",
            "inputs": {"department": "sales", "topic": "x", "sql": "DROP TABLE"},
        },
    ):
        assert live_flow.call(token, "run_workflow", arguments)["isError"] is True
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    agent = {t["name"] for t in live_flow.post(body, tokens.agent()).json()["result"]["tools"]}
    assert not agent & {"run_workflow", "list_workflows"}
