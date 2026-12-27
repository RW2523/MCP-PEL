"""W1 workspace against the real stack (ADR-0035): Keycloak sessions of the ``pel-workspace-test``
client (the browser sign-in itself is tested in console/tests), Cedar, the PostgreSQL registry,
preferences and audit log. The workspace shows exactly what the same person's MCP host may use,
writes need CSRF and the Origin, a person manages only their own sessions, and revocation of the
device applies at once."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p8_console import audit_count, tokens_for

pytestmark = pytest.mark.services
CLIENT = "pel-workspace-test"


@pytest.fixture
def live(real_settings: Settings) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"enable_workspace": True})
    yield from serve(build_real_gateway(settings), real_settings)


class Person:
    """One workspace browser session for a synthetic person."""

    def __init__(self, live: LiveReal, identities: dict[str, Any], user: str) -> None:
        assert live.gateway.workspace is not None
        self.store = live.gateway.workspace.sessions
        self.session = self.store.open_session(tokens_for(identities, user, CLIENT))
        root = live.url.rsplit("/mcp", 1)[0]
        self.origin = root
        self.base = root + "/workspace"
        self.cookie = f"pel_workspace_session={self.session.id}" if self.session else ""

    def request(self, method: str, path: str, body: Any = None, *, csrf: bool = True,
                origin: str | None = None) -> httpx2.Response:  # fmt: skip
        headers = {"Cookie": self.cookie}
        if method != "GET":
            headers["Origin"] = origin or self.origin
            if csrf and self.session is not None:
                headers["X-PEL-CSRF"] = self.session.csrf
        with httpx2.Client(timeout=15, follow_redirects=False) as http:
            return http.request(method, self.base + path, headers=headers, json=body)

    def get(self, path: str) -> httpx2.Response:
        return self.request("GET", path)


def mcp_tools(live: LiveReal, token: str) -> set[str]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    return {t["name"] for t in live.post(body, token).json()["result"]["tools"]}


def test_the_workspace_is_off_unless_switched_on(live_real: LiveReal) -> None:
    base = live_real.url.rsplit("/mcp", 1)[0]
    assert httpx2.get(f"{base}/workspace/api/v1/session").status_code == 404


def test_a_person_sees_what_their_mcp_host_may_use_and_nothing_more(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    for user in ("analyst-a", "employee-a", "hr-admin-a"):
        person = Person(live, identities, user)
        session = person.get("/api/v1/session")
        assert session.status_code == 200, user
        assert session.headers["cache-control"] == "no-store"
        body = session.json()
        assert body["user_id"] == f"user-{user}"
        assert body["device_id"] == "device-spark-workspace-test"
        assert "models" in body["sections"]
        shown = {t["name"] for t in person.get("/api/v1/capabilities").json()["tools"]}
        assert shown == mcp_tools(live, tokens.password("pel-test-runner", user)), user


def test_agents_operators_and_another_tenant_get_nothing(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    operator = Person(live, identities, "operator-a")
    assert operator.session is not None  # signed in, but the workspace is not for this role
    for path in ("/api/v1/session", "/api/v1/capabilities", "/api/v1/models"):
        assert operator.get(path).status_code == 403
    assert Person(live, identities, "analyst-b").session is None  # tenant A's device


def test_status_and_models_come_from_the_gateway_tools(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    person = Person(live, identities, "employee-a")
    status = person.get("/api/v1/status").json()
    assert status["gateway"] == "reachable"
    assert status["emergency_stop"] is False
    assert status["state"] in {"ok", "degraded"}
    models = person.get("/api/v1/models").json()
    assert set(models) == {"models", "backends"}


def test_preferences_need_csrf_and_the_origin_and_are_audited(
    live: LiveReal, identities: dict[str, Any], app_engine: Engine
) -> None:
    person = Person(live, identities, "employee-a")
    chosen = {
        "theme": "dark",
        "text_preference": "speed",
        "reduce_motion": True,
        "memory_enabled": False,
        "notify_finished": True,
    }  # memory_enabled since W2 (ADR-0036), notify_finished since W5 (ADR-0044)
    assert person.request("PUT", "/api/v1/preferences", chosen, csrf=False).status_code == 403
    forged = person.request("PUT", "/api/v1/preferences", chosen, origin="https://evil.example")
    assert forged.status_code == 403
    bad = person.request("PUT", "/api/v1/preferences", {**chosen, "theme": "neon"})
    assert bad.status_code == 422
    extra = person.request("PUT", "/api/v1/preferences", {**chosen, "role": "admin"})
    assert extra.status_code == 422
    before = audit_count(app_engine, "user-employee-a", "workspace_preferences", "allowed")
    saved = person.request("PUT", "/api/v1/preferences", chosen)
    assert saved.status_code == 200
    assert person.get("/api/v1/preferences").json() == chosen
    assert audit_count(app_engine, "user-employee-a", "workspace_preferences", "allowed") == (
        before + 1
    )
    reset = {"theme": "system", "text_preference": "quality", "reduce_motion": False}
    assert person.request("PUT", "/api/v1/preferences", reset).status_code == 200


def test_a_person_manages_only_their_own_sessions(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    here = Person(live, identities, "analyst-a")
    there = Person(live, identities, "analyst-a")
    colleague = Person(live, identities, "employee-a")
    listed = here.get("/api/v1/sessions").json()["sessions"]
    mine = {s["handle"]: s for s in listed}
    assert len(mine) >= 2
    assert sum(s["current"] for s in listed) == 1
    assert all(set(s) == {"handle", "label", "address", "current", "started_seconds_ago",
                          "seen_seconds_ago"} for s in listed)  # fmt: skip
    assert here.session is not None
    assert there.session is not None
    assert here.session.id not in str(listed)  # the cookie value is never shown
    other = there.session.handle
    # A colleague cannot end it (it reads like an unknown handle), the owner can.
    assert colleague.request("DELETE", f"/api/v1/sessions/{other}").status_code == 404
    assert there.get("/api/v1/session").status_code == 200
    assert here.request("DELETE", f"/api/v1/sessions/{other}").status_code == 200
    assert there.get("/api/v1/session").status_code == 401
    third = Person(live, identities, "analyst-a")
    ended = here.request("POST", "/api/v1/sessions/end-others", {}).json()["ended"]
    assert ended >= 1
    assert third.get("/api/v1/session").status_code == 401
    assert here.get("/api/v1/session").status_code == 200
    assert colleague.get("/api/v1/session").status_code == 200


def test_revoking_the_device_ends_the_workspace_at_once(
    live: LiveReal, identities: dict[str, Any], migrator: Engine
) -> None:
    person = Person(live, identities, "employee-a")
    assert person.get("/api/v1/capabilities").status_code == 200
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.clients SET revoked_at = now() WHERE client_id = :c"),
                   {"c": CLIENT})  # fmt: skip
    try:
        assert person.get("/api/v1/capabilities").status_code in {401, 403}
    finally:
        with migrator.begin() as db:
            db.execute(text("UPDATE pel.clients SET revoked_at = NULL WHERE client_id = :c"),
                       {"c": CLIENT})  # fmt: skip
    assert person.get("/api/v1/capabilities").status_code == 401  # the session ended with it


def test_each_session_has_a_request_budget(live: LiveReal, identities: dict[str, Any]) -> None:
    person = Person(live, identities, "employee-a")
    codes = [person.get("/api/v1/preferences").status_code for _ in range(70)]
    assert 429 in codes
    assert codes[0] == 200


def test_the_page_its_worker_and_manifest_are_served_with_tight_headers(live: LiveReal) -> None:
    base = live.url.rsplit("/mcp", 1)[0] + "/workspace"
    page = httpx2.get(base + "/")
    assert page.status_code == 200
    policy = page.headers["content-security-policy"]
    assert "script-src 'self'" in policy
    assert "worker-src 'self'" in policy
    assert "unsafe" not in policy
    assert "camera=()" in page.headers["permissions-policy"]
    worker = httpx2.get(base + "/sw.js")
    assert worker.headers["service-worker-allowed"] == "/workspace/"
    assert worker.headers["content-type"].startswith("text/javascript")
    manifest = httpx2.get(base + "/manifest.webmanifest")
    assert manifest.json()["scope"] == "./"
    assert httpx2.get(base + "/api/v1/session").status_code == 401
