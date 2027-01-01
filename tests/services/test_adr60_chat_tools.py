"""Tools in the chat (ADR-0060) against the real stack: Keycloak, Cedar, PostgreSQL, jobs, ledger
and audit. Only the model is a stand-in, so that it can also suggest what it must not."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.vector import QdrantStore
from tests.services.conftest import LiveReal, new_grant, serve
from tests.services.test_p4_generate_text import LOCK
from tests.services.test_w1_workspace import Person
from tests.services.test_w2_conversations import conversation, ok, send, settle

pytestmark = pytest.mark.services


class Chooser:
    """Answers the chooser's question with ``choice`` and any other with fixed words."""

    def __init__(self) -> None:
        self.choice: Any = {"tool": "talk", "arguments": []}
        self.asked: list[str] = []

    def pick(self, tool: str, **inputs: str) -> None:
        pairs = [{"name": k.replace("__", "."), "value": v} for k, v in inputs.items()]
        self.choice = {"tool": tool, "arguments": pairs}

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/version":
            return httpx2.Response(200, json={"version": "0.40.25"})
        if request.url.path == "/api/tags":
            models = [{"name": n, "digest": e["manifest_sha256"]} for n, e in LOCK.items()]
            return httpx2.Response(200, json={"models": models})
        sent = json.loads(request.content)
        said = "Synthetic words"
        if sent.get("format"):
            self.asked.append(sent["messages"][-1]["content"])
            said = json.dumps(self.choice)
        lines = [{"message": {"content": said}, "done": False},
                 {"message": {"content": ""}, "done": True, "eval_count": 9}]  # fmt: skip
        return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


@pytest.fixture
def model() -> Chooser:
    return Chooser()


@pytest.fixture
def live(real_settings: Settings, model: Chooser, scratch_collection: str) -> Iterator[LiveReal]:
    vectors = QdrantStore(
        api_key=read_secret(real_settings.secrets_dir, "qdrant_api_key"),
        collection=scratch_collection,
    )
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(model), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    settings = real_settings.model_copy(update={"enable_workspace": True})
    gateway = build_real_gateway(settings, adapters={"ollama": adapter}, vectors=vectors)
    yield from serve(gateway, real_settings)


@pytest.fixture
def analyst(live: LiveReal, identities: dict[str, Any], migrator: Engine) -> Person:
    new_grant(migrator, "user-analyst-a")
    return Person(live, identities, "analyst-a")


def choose(person: Person, cid: str, words: str) -> dict[str, Any]:
    return settle(person, send(person, cid, words, "assistant")["answer"]["id"])


def run(person: Person, mid: str, tool: str, arguments: dict[str, Any], **extra: Any) -> Any:
    body = {"tool": tool, "arguments": arguments, **extra}
    return person.request("POST", f"/api/v1/answers/{mid}/run", body)


def test_a_private_figure_is_asked_for_in_words_and_released_with_its_receipt(
    analyst: Person, model: Chooser, migrator: Engine
) -> None:
    cid = conversation(analyst)
    model.pick("compute_privately", operation="calculate_average",
               parameters__department="engineering")  # fmt: skip
    choice = choose(analyst, cid, "What is the average salary in engineering?")
    proposal = choice["proposal"]
    assert proposal["tool"] == "compute_privately"
    assert not proposal["missing"]
    assert proposal["runs_directly"]
    shown = ok(run(analyst, choice["id"], proposal["tool"], proposal["arguments"]), 201)["answer"]
    assert shown["state"] == "succeeded"
    assert shown["shown_once"]
    assert shown["result"]["result"]["value"] > 0
    assert shown["result"]["release"]["receipt_id"].startswith("rcpt-")
    # What was released is not kept: later the page says so and offers to run it again.
    with migrator.connect() as db:
        rows = db.execute(text("SELECT * FROM pel.workspace_messages WHERE conversation_id = :c"),
                          {"c": cid}).mappings().all()  # fmt: skip
    value = str(shown["result"]["result"]["value"])
    assert all(value not in str(dict(r)) for r in rows)
    assert ok(analyst.get(f"/api/v1/answers/{shown['id']}"))["state"] == "not_kept"
    # One suggestion runs once: the same click again gives the same answer, no second release.
    again = ok(run(analyst, choice["id"], proposal["tool"], proposal["arguments"]), 201)["answer"]
    assert again["id"] == shown["id"]
    assert again["state"] == "not_kept"


def test_a_change_runs_only_with_the_persons_confirmation(analyst: Person, model: Chooser) -> None:
    cid = conversation(analyst)
    name = f"Synthetic {uuid4().hex[:8]}"
    model.pick("create_collection", name=name)
    choice = choose(analyst, cid, "Make a collection")
    assert choice["proposal"]["tool"] == "create_collection"
    assert not choice["proposal"]["runs_directly"]

    def collections() -> list[dict[str, Any]]:
        rows = ok(analyst.request("POST", "/api/v1/tools/list_collections", {}))["collections"]
        return [c for c in rows if c["name"] == name]

    refused = run(analyst, choice["id"], "create_collection", {"name": name})
    assert refused.status_code == 409
    assert refused.json()["error"] == "confirmation_required"
    assert collections() == []
    ok(run(analyst, choice["id"], "create_collection", {"name": name}, confirmed=True), 201)
    (made,) = collections()
    ok(analyst.request("POST", "/api/v1/tools/delete_collection",
                       {"collection_id": made["collection_id"]}))  # fmt: skip


def test_the_model_cannot_choose_what_the_person_may_not_use(
    live: LiveReal, identities: dict[str, Any], migrator: Engine, model: Chooser
) -> None:
    new_grant(migrator, "user-employee-a")
    person = Person(live, identities, "employee-a")
    cid = conversation(person)
    offered = {t["name"] for t in ok(person.get("/api/v1/capabilities"))["tools"]}
    assert "compute_privately" not in offered
    model.pick("compute_privately", operation="calculate_average",
               parameters__department="engineering")  # fmt: skip
    choice = choose(person, cid, "What is the average salary in engineering?")
    assert choice["proposal"]["tool"] == "talk"
    assert "compute_privately" not in model.asked[-1]
    # Asking for it directly, as a changed page could, is refused as well.
    arguments = {"operation": "calculate_average", "parameters": {"department": "engineering"}}
    for refused in (
        run(person, choice["id"], "compute_privately", arguments, confirmed=True),
        person.request("POST", f"/api/v1/conversations/{cid}/tools", {
            "tool": "compute_privately", "arguments": arguments, "confirmed": True}),
    ):  # fmt: skip
        assert refused.status_code == 403
        assert refused.json()["error"] == "not_permitted"


def test_nobody_runs_or_reads_another_persons_suggestion(
    live: LiveReal, identities: dict[str, Any], migrator: Engine, analyst: Person, model: Chooser
) -> None:
    model.pick("list_my_jobs")
    choice = choose(analyst, conversation(analyst), "Show my jobs")
    new_grant(migrator, "user-employee-a")
    other = Person(live, identities, "employee-a")
    assert run(other, choice["id"], "list_my_jobs", {}).status_code == 404
    assert other.get(f"/api/v1/answers/{choice['id']}").status_code == 404


def test_the_tools_menu_runs_one_call_and_wrong_inputs_leave_nothing_behind(
    analyst: Person, model: Chooser
) -> None:
    cid = conversation(analyst)
    path = f"/api/v1/conversations/{cid}/tools"
    wrong = analyst.request("POST", path, {
        "tool": "estimate_job_resources", "arguments": {"tool": "rm -rf"}, "confirmed": True})  # fmt: skip
    assert wrong.status_code == 422
    assert ok(analyst.get(f"/api/v1/conversations/{cid}"))["messages"] == []
    key = str(uuid4())
    body = {"tool": "estimate_job_resources", "arguments": {"tool": "generate_text"},
            "confirmed": True, "client_key": key}  # fmt: skip
    first = ok(analyst.request("POST", path, body), 201)
    assert first["answer"]["state"] == "succeeded"
    assert first["answer"]["result"]
    second = ok(analyst.request("POST", path, body), 201)  # the reply was lost: sent again
    assert second["message"]["id"] == first["message"]["id"]
    assert model.asked == []  # no model took part


def test_hostile_suggestions_become_an_ordinary_answer(analyst: Person, model: Chooser) -> None:
    cid = conversation(analyst)
    for choice in (
        {"tool": "run_shell", "arguments": [{"name": "command", "value": "id"}]},
        {"tool": "start_voice_session", "arguments": []},
        ["not", "an", "object"],
    ):
        model.choice = choice
        said = choose(analyst, cid, "Do something")
        if said["state"] == "succeeded":
            assert said["proposal"]["tool"] == "talk", choice
        else:  # the structured output's own check already refused the shape
            assert said["state"] == "failed", said
    # An id that is not in the person's list is never filled in.
    model.pick("delete_artifact", artifact_id="art-" + "0" * 32)
    said = choose(analyst, cid, "Delete a file")
    assert said["proposal"]["missing"] == ["artifact_id"]
    assert not said["proposal"]["runs_directly"]
