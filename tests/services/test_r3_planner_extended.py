"""The Auto planner's extended scope end to end (ADR-0058): real tokens, Cedar, approvals, jobs and
documents; only the models are scripted, so each test chooses what the "planner" proposes, hostile
plans included. What is shown here is that a plan can never do more than the person could."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST as OLLAMA_MANIFEST
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.vllm import MANIFEST as VLLM_MANIFEST
from pel_core.adapters.vllm import VllmAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.jobs.ask import NEEDS_AN_ID
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.vector import QdrantStore
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p5_documents import LOCK, FakeOllama, finish, index
from tests.services.test_p45_ask import FakePlanner, ask, names

pytestmark = pytest.mark.services
HOTEL = "Travel policy.\n\nThe hotel limit is 180 euros per night. Clause TR-12 names Lisbon."
BRIEF = {"department": "sales", "topic": "hotel limit"}


@pytest.fixture
def planner() -> FakePlanner:
    return FakePlanner()


@pytest.fixture
def ollama() -> FakeOllama:
    return FakeOllama()


def gateway(settings: Settings, planner: FakePlanner, ollama: FakeOllama, collection: str,
            tmp_path: Path) -> Iterator[LiveReal]:  # fmt: skip
    profile = tmp_path / "planner.sh"
    profile.write_text("#!/bin/sh\nexit 0\n")
    profile.chmod(0o700)
    for suffix in ("code.sha256", "config.sha256"):
        (tmp_path / f"planner.{suffix}").write_text("")
    (tmp_path / "weights").mkdir()
    (tmp_path / "weights" / "config.json").write_text("{}")

    def small(path: Path) -> Any:
        manifest = load_manifest(path)
        size = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
        return manifest.model_copy(update={"resources": size})

    adapters: dict[str, Any] = {
        "vllm-qwen4": VllmAdapter(
            transport=httpx2.MockTransport(planner), profile=profile, weights=tmp_path / "weights",
            manifest=small(VLLM_MANIFEST),
        ),
        "ollama": OllamaAdapter(
            lock=LOCK, transport=httpx2.MockTransport(ollama), profile=Path("/bin/true"),
            manifest=small(OLLAMA_MANIFEST),
        ),
    }  # fmt: skip
    vectors = QdrantStore(
        api_key=read_secret(settings.secrets_dir, "qdrant_api_key"), collection=collection
    )
    yield from serve(build_real_gateway(settings, adapters=adapters, vectors=vectors), settings)


@pytest.fixture
def live(real_settings: Settings, planner: FakePlanner, ollama: FakeOllama,
         scratch_collection: str, tmp_path: Path) -> Iterator[LiveReal]:  # fmt: skip
    settings = real_settings.model_copy(update={"planner_extended": True, "execution_cache": False})
    yield from gateway(settings, planner, ollama, scratch_collection, tmp_path)


@pytest.fixture
def measured(real_settings: Settings, planner: FakePlanner, ollama: FakeOllama,
             scratch_collection: str, tmp_path: Path) -> Iterator[LiveReal]:  # fmt: skip
    settings = real_settings.model_copy(update={"execution_cache": False})
    yield from gateway(settings, planner, ollama, scratch_collection, tmp_path)


def plan(intent: str, *steps: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {"intent": intent, "steps": [{"capability": c, "arguments": a} for c, a in steps]}


def test_a_planned_workflow_runs_as_the_persons_own_job(
    live: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [plan("workflow_task", ("list_workflows", {}),
                          ("run_workflow", {"workflow": "department_brief_v1", "inputs": BRIEF}))]  # fmt: skip
    result = ask(live, token, "Run the department brief for sales about the hotel limit.")
    assert [s["outcome"] for s in result["steps"]] == ["succeeded", "succeeded"], result
    listed = next(r for r in result["results"] if r["capability"] == "list_workflows")
    assert listed["output"]["workflows"]
    (job,) = result["started"]
    assert (job["capability"], job["state"], job["review_id"]) == ("run_workflow", "started", None)
    body = live.call(token, "get_job_status", {"job_id": job["job_id"]})["structuredContent"]
    assert finish(live, token, body)["state"] in {
        "succeeded",
        "failed",
    }  # an ordinary job of theirs
    other = tokens.password("pel-test-runner", "employee-a")
    assert live.call(other, "get_job_status", {"job_id": job["job_id"]})["isError"] is True


def test_a_planned_workflow_with_a_reviewed_step_still_waits_for_the_owner(
    live: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    reviewed = {"workflow": "department_brief_reviewed_v1", "inputs": BRIEF}
    direct = live.call(token, "run_workflow", {**reviewed, "wait_seconds": 0})["structuredContent"]
    planner.plans = [plan("workflow_task", ("run_workflow", reviewed))]
    result = ask(live, token, "Run the reviewed department brief for sales about the hotel limit.")
    (entry,) = result["started"]
    if direct.get("code") == "APPROVAL_REQUIRED":  # asked before the job, exactly as directly
        assert (entry["state"], entry["job_id"]) == ("needs_approval", None)
        assert entry["review_id"]
        return
    body = live.call(token, "get_job_status", {"job_id": entry["job_id"]})["structuredContent"]
    assert body["state"] in {"queued", "running", "awaiting_approval"}, body
    live.call(token, "cancel_job", {"job_id": entry["job_id"]})
    live.call(token, "cancel_job", {"job_id": direct["job_id"]})


def test_a_summary_of_somebody_elses_document_is_refused_and_nothing_starts(
    live: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    theirs = index(live, tokens.password("pel-test-runner-b", "analyst-b"), HOTEL)
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [plan("document_review", ("summarize_documents", {"document_ids": [theirs]}))]
    result = ask(live, token, f"Summarise {theirs}.")
    assert result["steps"][0]["outcome"] == "POLICY_DENIED"
    assert result.get("started", []) == []
    assert "180" not in json.dumps(result)


def test_an_id_the_model_made_up_is_never_used(
    live: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    mine = index(live, token, HOTEL)  # real, and theirs, but not what they asked about
    planner.plans = [plan("document_review", ("summarize_documents", {"document_ids": [mine]}))]
    result = ask(live, token, "Summarise the contract.")
    assert result["rejection"] == "unknown_identifier"
    assert (result["steps"], result["answer"]) == ([], NEEDS_AN_ID)


def test_a_collection_may_be_named_and_only_its_owner_has_it(
    live: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    other = tokens.password("pel-test-runner", "employee-a")
    made = live.call(token, "create_collection",
                     {"name": "Orion trips", "document_ids": [index(live, token, HOTEL)]})  # fmt: skip
    group = made["structuredContent"]["collection_id"]
    try:
        planner.plans = [plan("document_review", ("summarize_documents", {"collection_id": group}))]
        result = ask(live, token, "Summarise my orion trips collection.")
        assert result["started"][0]["state"] == "started", result
        assert group in "".join(planner.seen_by_model)
        planner.seen_by_model.clear()
        planner.plans = [plan("document_review", ("list_collections", {}))]
        result = ask(live, other, "Summarise my orion trips collection.")
        assert group not in "".join(planner.seen_by_model)
        assert group not in json.dumps(result)
    finally:
        live.call(token, "delete_collection", {"collection_id": group})


def test_the_planner_is_offered_only_tools_the_person_has(
    live: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    for who in ("analyst-a", "employee-a"):
        token = tokens.password("pel-test-runner", who)
        planner.seen_by_model.clear()
        ask(live, token, "What can you do?")
        offered = set(re.findall(r'"name": ?"([a-z_]+)"', planner.seen_by_model[0]))
        assert "answer_from_graph" in offered
        assert offered <= set(names(live, token)), offered - set(names(live, token))


def test_without_the_setting_the_new_tools_are_neither_offered_nor_accepted(
    measured: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [plan("workflow_task", ("list_workflows", {}))]
    result = ask(measured, token, "Which workflows are there?")
    assert (result["rejection"], result["steps"]) == ("not_a_proposal", [])
    assert "run_workflow" not in planner.seen_by_model[0]


def test_a_planned_search_without_a_number_of_results_still_answers(
    measured: LiveReal, tokens: Tokens, planner: FakePlanner
) -> None:
    """Found while extending the planner: the argument is optional, and leaving it out ended the
    whole question with an internal error. Fails on the code at bd6dcab."""
    token = tokens.password("pel-test-runner", "analyst-a")
    document = index(measured, token, HOTEL)
    planner.plans = [plan("document_question", ("search_documents", {"query": "hotel limit"}))]
    result = ask(measured, token, "Find the passage about the hotel limit.")
    assert result["steps"] == [{"capability": "search_documents", "outcome": "succeeded"}]
    assert document in json.dumps(result["results"])
