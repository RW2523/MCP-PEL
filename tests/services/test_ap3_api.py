"""AP3 (ADR-0045) against the real stack: an application's conversations are the person's own
workspace conversations (same rows, same call path), behind the ``conversations`` scope, without
the person's saved notes; the event feed and notifications are content-free and follow a cursor;
``devices`` shows this application and the person's workspace sessions. Scripted models only."""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from pel_core.api.app import FINISHED_NOTICE
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens
from tests.services.test_ap2_api import App
from tests.services.test_ap2_api import scopes as ap2_scopes
from tests.services.test_p4_generate_text import FakeOllama
from tests.services.test_p45_ask import FakePlanner
from tests.services.test_w1_workspace import Person
from tests.services.test_w2_conversations import live as w2_live

pytestmark = pytest.mark.services
CHAT = ("conversations:read", "conversations:write", "local_inference:write", "jobs:read")
FINISHED = {"succeeded", "failed", "canceled", "timed_out", "unavailable"}


@pytest.fixture
def ollama() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def scopes(migrator: Engine) -> Iterator[Any]:
    yield from ap2_scopes.__wrapped__(migrator)  # type: ignore[attr-defined]


@pytest.fixture
def live(real_settings: Settings, tmp_path: Path, ollama: FakeOllama) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"enable_documents": True, "enable_app_api": True})
    yield from w2_live.__wrapped__(settings, FakePlanner(), ollama, tmp_path)  # type: ignore[attr-defined]


def settle(app: App, mid: str, seconds: float = 30) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while True:
        shown = app.get(f"/answers/{mid}")
        assert shown.status_code == 200, shown.text
        if shown.json()["state"] in FINISHED:
            return dict(shown.json())
        assert time.monotonic() < deadline, shown.json()
        time.sleep(0.2)


def test_conversations_need_their_scope_and_are_the_same_as_in_the_workspace(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], scopes: Any
) -> None:
    app = App(live, tokens, "employee-a")
    assert app.get("/conversations").status_code == 403  # the seeded app has no such scope
    scopes(*CHAT)
    made = app.request("POST", "/conversations", {"title": "Synthetic AP3 chat"})
    assert made.status_code == 201, made.text
    cid = made.json()["id"]
    sent = app.request("POST", f"/conversations/{cid}/messages",
                       {"body": "Synthetic question: what is 12 times 17?", "mode": "text"})  # fmt: skip
    assert sent.status_code == 201, sent.text
    shown = settle(app, sent.json()["answer"]["id"])
    assert shown["state"] == "succeeded", shown
    browser = Person(live, identities, "employee-a")  # the same person in the workspace
    there = browser.get(f"/api/v1/conversations/{cid}").json()
    assert [m["role"] for m in there["messages"]] == ["user", "assistant"]
    started_there = browser.request("POST", "/api/v1/conversations", {"title": "From the browser"})
    listed = {c["id"] for c in app.get("/conversations").json()["conversations"]}
    assert {cid, started_there.json()["id"]} <= listed
    assert app.get("/conversations").json()["memory_allowed"] is False
    scopes("conversations:read")  # reading still works; writing does not
    assert app.request("DELETE", f"/conversations/{cid}").status_code == 403
    scopes(*CHAT)
    for gone in (cid, started_there.json()["id"]):
        assert app.request("DELETE", f"/conversations/{gone}").status_code == 200


def test_an_apps_messages_never_carry_the_persons_saved_notes(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], ollama: FakeOllama, scopes: Any
) -> None:
    scopes(*CHAT)
    browser = Person(live, identities, "employee-a")
    prefs = browser.get("/api/v1/preferences").json()
    browser.request("PUT", "/api/v1/preferences", {**prefs, "memory_enabled": True})
    note = f"Synthetic private note {secrets.token_hex(4)}"
    added = browser.request("POST", "/api/v1/memory", {"body": note})
    try:
        app = App(live, tokens, "employee-a")
        cid = app.request("POST", "/conversations", {"title": "Synthetic notes"}).json()["id"]
        sent = app.request("POST", f"/conversations/{cid}/messages",
                           {"body": "Synthetic: answer me", "mode": "text"})  # fmt: skip
        settle(app, sent.json()["answer"]["id"])
        assert note not in ollama.chats[-1]["messages"][-1]["content"]
        app.request("DELETE", f"/conversations/{cid}")
    finally:
        if added.status_code == 201:
            browser.request("DELETE", f"/api/v1/memory/{added.json()['id']}")
        browser.request("PUT", "/api/v1/preferences", {**prefs, "memory_enabled": False})


def test_people_never_see_each_others_conversations_through_an_app(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    scopes(*CHAT)
    mine = App(live, tokens, "employee-a")
    cid = mine.request("POST", "/conversations", {"title": "Synthetic mine"}).json()["id"]
    theirs = App(live, tokens, "analyst-a")
    assert theirs.get(f"/conversations/{cid}").status_code == 404
    assert theirs.request("DELETE", f"/conversations/{cid}").status_code == 404
    assert cid not in {c["id"] for c in theirs.get("/conversations").json()["conversations"]}
    assert mine.request("DELETE", f"/conversations/{cid}").status_code == 200


def test_events_and_notifications_are_content_free_and_follow_a_cursor(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    scopes("jobs:read", "jobs:write", "self_service:read", "access_requests:read")
    app = App(live, tokens, "employee-a")
    start = app.get("/events")
    assert start.status_code == 200
    cursor = start.json()["next"]
    job = app.request("POST", "/tools/submit_mock_task",
                      {"duration_ms": 50, "value": secrets.randbelow(1000)}).json()["job_id"]  # fmt: skip
    deadline = time.monotonic() + 30
    seen: list[dict[str, Any]] = []
    while not any(e["id"] == job and e["state"] == "succeeded" for e in seen):
        assert time.monotonic() < deadline, seen
        time.sleep(0.3)
        page = app.get(f"/events?after={cursor}" if cursor else "/events").json()
        seen += page["items"]
        cursor = page["next"] or cursor
    for event in seen:
        assert set(event) <= {"kind", "id", "state", "at", "tool"}, event
    again = app.get(f"/events?after={cursor}").json()
    assert all(e["id"] != job or e["state"] != "succeeded" for e in again["items"])
    finished = app.get("/notifications").json()["items"]
    mine = [n for n in finished if n["job_id"] == job]
    assert mine
    assert mine[0] == {"kind": "job_finished", "job_id": job, "text": FINISHED_NOTICE,
                       "at": mine[0]["at"]}  # fmt: skip
    assert app.get("/events?after=not-a-cursor").status_code == 422
    assert app.get("/events?since=1").status_code == 422
    scopes("jobs:read")  # without self_service:read the job list is not this app's to read
    assert all(e["kind"] != "job" for e in app.get("/events").json()["items"])


def test_devices_shows_this_app_and_the_persons_workspace_sessions(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], scopes: Any
) -> None:
    browser = Person(live, identities, "employee-a")
    assert browser.session is not None
    app = App(live, tokens, "employee-a")
    shown = app.get("/devices")
    assert shown.status_code == 200
    body = shown.json()
    assert body["this_application"]["client_id"] == "pel-app-test"
    assert body["this_application"]["device_id"] == "app-test"
    assert browser.session.handle in {s["handle"] for s in body["workspace_sessions"]}
    assert browser.session.id not in shown.text  # a cookie value is never shown
    scopes("jobs:read")
    assert app.get("/devices").status_code == 403
