"""W2 conversations against the real stack (ADR-0036): Keycloak sessions of the workspace test
client, Cedar, the PostgreSQL registry, jobs, ledger, receipts and audit log. Only the models are
stand-ins: a scripted planner (as in the ``ask`` tests) and a scripted Ollama.

A message runs through the gateway's one call path under the person's own context; answers are
fetched again each time, so a revoked grant withdraws them; no answer content is stored by the
workspace; people never see one another's conversations; writes need CSRF."""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST as OLLAMA_MANIFEST
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.vllm import MANIFEST as VLLM_MANIFEST
from pel_core.adapters.vllm import VllmAdapter
from pel_core.cli import revoke_grant
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, new_grant, serve
from tests.services.test_p4_generate_text import LOCK, FakeOllama
from tests.services.test_p45_ask import FakePlanner, aggregate
from tests.services.test_w1_workspace import Person

pytestmark = pytest.mark.services
ONCE = secrets.token_hex(6)
"""In words an earlier run must not have used: its answer would be reused for an hour (ADR-0041)."""
FINISHED = {"succeeded", "failed", "canceled", "timed_out", "unavailable"}


@pytest.fixture
def planner() -> FakePlanner:
    return FakePlanner()


@pytest.fixture
def ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def live(
    real_settings: Settings, planner: FakePlanner, ollama: FakeOllama, tmp_path: Path
) -> Iterator[LiveReal]:
    vllm = load_manifest(VLLM_MANIFEST)
    small = vllm.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    profile = tmp_path / "planner.sh"
    profile.write_text("#!/bin/sh\nexit 0\n")
    profile.chmod(0o700)
    for suffix in ("code.sha256", "config.sha256"):
        (tmp_path / f"planner.{suffix}").write_text("")
    (tmp_path / "weights").mkdir()
    (tmp_path / "weights" / "config.json").write_text("{}")
    planner_adapter = VllmAdapter(
        transport=httpx2.MockTransport(planner), profile=profile, weights=tmp_path / "weights",
        manifest=vllm.model_copy(update={"resources": small}),
    )  # fmt: skip
    text_manifest = load_manifest(OLLAMA_MANIFEST)
    text_small = text_manifest.resources.model_copy(
        update={"memory_gib": 1.0, "peak_memory_gib": 1.0}
    )
    text_adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(ollama), profile=Path("/bin/true"),
        manifest=text_manifest.model_copy(update={"resources": text_small}),
    )  # fmt: skip
    settings = real_settings.model_copy(update={"enable_workspace": True})
    gateway = build_real_gateway(
        settings, adapters={"vllm-qwen4": planner_adapter, "ollama": text_adapter}
    )
    yield from serve(gateway, real_settings)


def ok(response: httpx2.Response, status: int = 200) -> Any:
    assert response.status_code == status, (response.status_code, response.text)
    return response.json()


def conversation(person: Person, title: str = "Synthetic chat") -> str:
    return str(ok(person.request("POST", "/api/v1/conversations", {"title": title}), 201)["id"])


def send(person: Person, cid: str, body: str, mode: str = "auto", **extra: Any) -> dict[str, Any]:
    sent = person.request(
        "POST", f"/api/v1/conversations/{cid}/messages", {"body": body, "mode": mode, **extra}
    )
    return dict(ok(sent, 201))


def settle(person: Person, mid: str, seconds: float = 30) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while True:
        shown = dict(ok(person.get(f"/api/v1/answers/{mid}")))
        if shown["state"] in FINISHED:
            return shown
        assert time.monotonic() < deadline, shown
        time.sleep(0.2)


def stored(engine: Engine, cid: str) -> list[dict[str, Any]]:
    with engine.connect() as db:
        rows = db.execute(
            text(
                "SELECT role, body, job_id, tool FROM pel.workspace_messages "
                "WHERE conversation_id = :c ORDER BY seq"
            ),
            {"c": cid},
        ).mappings()
        return [dict(r) for r in rows]


def test_an_auto_message_is_planned_released_receipted_and_stored_without_its_answer(
    live: LiveReal, identities: dict[str, Any], planner: FakePlanner, migrator: Engine,
    app_engine: Engine,
) -> None:  # fmt: skip
    new_grant(migrator, "user-analyst-a")
    person = Person(live, identities, "analyst-a")
    session = ok(person.get("/api/v1/session"))
    assert "chat" in session["sections"]
    assert session["modes"] == ["assistant", "auto", "text"]
    cid = conversation(person)
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    sent = send(person, cid, "What is the average salary in engineering?")
    assert "job_id" not in sent["answer"]
    shown = settle(person, sent["answer"]["id"])
    assert shown["state"] == "succeeded", shown
    (release,) = shown["result"]["releases"]
    value = release["result"]["value"]
    receipt = release["release"]["receipt_id"]
    assert shown["result"]["answer"] == f"The value is {value:,}."
    checked = ok(person.request("POST", f"/api/v1/receipts/{receipt}/verify", {}))
    assert checked["valid"] is True
    assert checked["capability"] == "compute_privately"

    rows = stored(app_engine, cid)
    assert [r["role"] for r in rows] == ["user", "assistant"]
    assert rows[1]["body"] is None
    assert rows[1]["tool"] == "ask"
    assert rows[1]["job_id"].startswith("job-")
    with app_engine.connect() as db:  # the released number is nowhere in the workspace tables
        dump = db.execute(text(
            "SELECT string_agg(coalesce(body, '') || coalesce(job_id, ''), ' ') "
            "FROM pel.workspace_messages WHERE conversation_id = :c"), {"c": cid}).scalar_one()  # fmt: skip
    assert f"{value}" not in dump.replace(rows[1]["job_id"], "")

    view = ok(person.get(f"/api/v1/conversations/{cid}"))  # the conversation, from any device
    assert [m["role"] for m in view["messages"]] == ["user", "assistant"]
    assert view["messages"][1]["result"]["releases"][0]["result"]["value"] == value


def test_a_revoked_grant_withdraws_the_answers_it_released(
    live: LiveReal, identities: dict[str, Any], planner: FakePlanner, migrator: Engine,
) -> None:  # fmt: skip
    grant = new_grant(migrator, "user-analyst-a")
    person = Person(live, identities, "analyst-a")
    cid = conversation(person)
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    sent = send(person, cid, "Average salary in engineering?")
    assert settle(person, sent["answer"]["id"])["state"] == "succeeded"
    revoke_grant(migrator, grant)
    person = Person(live, identities, "analyst-a")  # a fresh session: without a grant
    shown = ok(person.get(f"/api/v1/answers/{sent['answer']['id']}"))
    assert shown["state"] == "unavailable"
    assert "result" not in shown
    view = ok(person.get(f"/api/v1/conversations/{cid}"))
    assert "result" not in view["messages"][1]
    new_grant(migrator, "user-analyst-a")


def test_text_messages_carry_the_conversation_and_opted_in_notes_as_context(
    live: LiveReal, identities: dict[str, Any], ollama: FakeOllama,
) -> None:  # fmt: skip
    person = Person(live, identities, "employee-a")
    cid = conversation(person)
    first = send(person, cid, f"Synthetic question QZX-PLUM {ONCE}: 12 times 17?", "text")
    shown = settle(person, first["answer"]["id"])
    assert shown["state"] == "succeeded", shown
    assert shown["result"]["text"] == "12 x 17 = 204"

    def forget() -> None:  # a person keeps at most 20 notes: this run's or an earlier one's
        for item in ok(person.get("/api/v1/memory"))["items"]:
            if item["body"] == "Synthetic note: answer briefly":
                ok(person.request("DELETE", f"/api/v1/memory/{item['id']}"))

    forget()
    ok(person.request("POST", "/api/v1/memory", {"body": "Synthetic note: answer briefly"}), 201)
    settle(person, send(person, cid, "And twice that?", "text")["answer"]["id"])
    prompt = ollama.chats[-1]["messages"][-1]["content"]
    assert "QZX-PLUM" in prompt
    assert "12 x 17 = 204" in prompt
    assert "Synthetic note" not in prompt  # memory is off until the person turns it on

    prefs = ok(person.get("/api/v1/preferences"))
    ok(person.request("PUT", "/api/v1/preferences", {**prefs, "memory_enabled": True}))
    settle(person, send(person, cid, "Once more?", "text")["answer"]["id"])
    assert "Synthetic note: answer briefly" in ollama.chats[-1]["messages"][-1]["content"]
    ok(person.request("PUT", "/api/v1/preferences", {**prefs, "memory_enabled": False}))
    forget()


def test_a_repeated_question_comes_back_with_its_answer_at_once(
    live: LiveReal, identities: dict[str, Any], ollama: FakeOllama
) -> None:
    """The execution cache finishes the second job when it is made. The page asks again only about
    unfinished answers, so a finished one without its result stayed empty (found 2026-12-31)."""
    person = Person(live, identities, "employee-a")
    question = f"Synthetic question {uuid4()}: what is 12 times 17?"
    first = settle(person, send(person, conversation(person), question, "text")["answer"]["id"])
    assert first["result"]["text"] == "12 x 17 = 204"
    asked = len(ollama.chats)
    again = send(person, conversation(person), question, "text")["answer"]
    assert len(ollama.chats) == asked  # reused, not computed
    assert again["state"] == "succeeded"
    assert again["result"] == first["result"]


def test_people_never_see_or_change_one_anothers_conversations(
    live: LiveReal, identities: dict[str, Any],
) -> None:  # fmt: skip
    owner = Person(live, identities, "employee-a")
    cid = conversation(owner, "Private synthetic title")
    sent = send(owner, cid, "Synthetic question: hello", "text")
    project = ok(owner.request("POST", "/api/v1/projects", {"name": "Synthetic project"}), 201)
    stranger = Person(live, identities, "analyst-a")
    assert stranger.get(f"/api/v1/conversations/{cid}").status_code == 404
    assert stranger.get(f"/api/v1/answers/{sent['answer']['id']}").status_code == 404
    for method, path, body in (
        ("PATCH", f"/api/v1/conversations/{cid}", {"title": "mine"}),
        ("DELETE", f"/api/v1/conversations/{cid}", None),
        ("POST", f"/api/v1/conversations/{cid}/messages", {"body": "hi", "mode": "text"}),
        ("POST", f"/api/v1/answers/{sent['answer']['id']}/cancel", {}),
        ("POST", f"/api/v1/messages/{sent['message']['id']}/retry", {}),
        ("DELETE", f"/api/v1/projects/{project['id']}", None),
    ):
        assert stranger.request(method, path, body).status_code == 404, (method, path)
    listed = ok(stranger.get("/api/v1/conversations?q=Private"))
    assert listed["conversations"] == []
    assert listed["projects"] == []
    assert ok(owner.get(f"/api/v1/conversations/{cid}"))["title"] == "Private synthetic title"


def test_writes_need_the_csrf_token_and_the_origin(
    live: LiveReal, identities: dict[str, Any], app_engine: Engine,
) -> None:  # fmt: skip
    person = Person(live, identities, "employee-a")
    cid = conversation(person)
    path = f"/api/v1/conversations/{cid}/messages"
    body = {"body": "Synthetic: forged", "mode": "text"}
    assert person.request("POST", path, body, csrf=False).status_code == 403
    assert person.request("POST", path, body, origin="https://evil.example").status_code == 403
    assert stored(app_engine, cid) == []


def test_cancel_then_retry_starts_a_new_job_and_search_rename_delete_work(
    live: LiveReal, identities: dict[str, Any], ollama: FakeOllama, app_engine: Engine,
) -> None:  # fmt: skip
    person = Person(live, identities, "employee-a")
    cid = conversation(person, "Synthetic budget notes")
    ollama.hold.clear()  # the model "thinks" until released
    try:
        sent = send(person, cid, f"Synthetic: a long answer please {ONCE}stop", "text")
        stopped = ok(person.request("POST", f"/api/v1/answers/{sent['answer']['id']}/cancel", {}))
        assert stopped["state"] in {"canceled", "cancel_requested"}
        # Still held: a job that finishes before it hears the stop may say so (jobs.states), and
        # since ADR-0061 a job starts at once, so releasing the model first would be a race.
        assert settle(person, sent["answer"]["id"])["state"] == "canceled"
    finally:
        ollama.hold.set()
    again = ok(person.request("POST", f"/api/v1/messages/{sent['message']['id']}/retry", {}), 201)
    assert again["answer"]["id"] != sent["answer"]["id"]
    assert settle(person, again["answer"]["id"])["state"] == "succeeded"
    assert len({r["job_id"] for r in stored(app_engine, cid) if r["role"] == "assistant"}) == 2

    ok(person.request("PATCH", f"/api/v1/conversations/{cid}", {"title": "Synthetic renamed"}))
    found = ok(person.get(f"/api/v1/conversations?q={ONCE}stop"))["conversations"]
    assert [c["title"] for c in found] == ["Synthetic renamed"]
    ok(person.request("DELETE", f"/api/v1/conversations/{cid}"))
    assert person.get(f"/api/v1/conversations/{cid}").status_code == 404
    assert stored(app_engine, cid) == []


def test_preview_runs_nothing_and_a_lost_reply_does_not_start_a_second_job(
    live: LiveReal, identities: dict[str, Any], ollama: FakeOllama, app_engine: Engine,
) -> None:  # fmt: skip
    person = Person(live, identities, "employee-a")
    before = len(ollama.chats)
    preview = ok(person.request("POST", "/api/v1/preview", {"body": "Synthetic", "mode": "text"}))
    assert preview["permitted"] is True
    assert preview["runs_as_job"] is True
    assert len(ollama.chats) == before
    cid = conversation(person)
    first = send(person, cid, "Synthetic: once", "text", client_key="browser-key-0001")
    again = send(person, cid, "Synthetic: once", "text", client_key="browser-key-0001")
    assert again["answer"]["id"] == first["answer"]["id"]
    settle(person, first["answer"]["id"])
    assert [r["role"] for r in stored(app_engine, cid)] == ["user", "assistant"]


def test_audit_names_the_action_never_the_words(
    live: LiveReal, identities: dict[str, Any], app_engine: Engine,
) -> None:  # fmt: skip
    person = Person(live, identities, "employee-a")
    cid = conversation(person, "Synthetic secret-looking title QZX-AUDIT")
    ok(person.request("DELETE", f"/api/v1/conversations/{cid}"))
    with app_engine.connect() as db:
        bodies = db.execute(text(
            "SELECT body_canonical FROM pel.audit_events WHERE body_canonical LIKE :a "
            "ORDER BY at DESC LIMIT 5"), {"a": '%"capability":"workspace_conversations"%'}).scalars().all()  # fmt: skip
    assert bodies
    assert not any("QZX-AUDIT" in b for b in bodies)
