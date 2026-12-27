"""AP2 (ADR-0045) against the real stack: the ``/api/v1`` application API with real Keycloak tokens
of the synthetic application ``pel-app-test``, the registry, Cedar, jobs, the ledger and audit.
Models are W2's scripted stand-ins (no GPU).

Only ``pel-api`` bearer tokens sign in; the API shows and runs what MCP would for the same
person, narrowed by the app's scopes; every resource route ends as its tool does over MCP;
files show details only; idempotency keys work where a tool declares them and are refused
where not; abuse is refused with a 4xx; revocation and scope changes apply at once."""

from __future__ import annotations

import base64
import secrets
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.api.routes import ROUTES
from pel_core.applications import revoke_app, set_app_scopes
from pel_core.catalog import SCOPE_GROUPS
from pel_core.cli import TEST_APP_SCOPES
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens
from tests.services.test_p4_generate_text import FakeOllama
from tests.services.test_p45_ask import FakePlanner
from tests.services.test_w1_workspace import mcp_tools
from tests.services.test_w2_conversations import live as w2_live

pytestmark = pytest.mark.services
APP = "pel-app-test"
EVERY_SCOPE = tuple(f"{g}:{m}" for g in SCOPE_GROUPS.values() for m in ("read", "write"))


@pytest.fixture
def live(real_settings: Settings, tmp_path: Path) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"enable_documents": True, "enable_app_api": True})
    yield from w2_live.__wrapped__(settings, FakePlanner(), FakeOllama(), tmp_path)  # type: ignore[attr-defined]


@pytest.fixture
def scopes(migrator: Engine) -> Iterator[Any]:
    """Set the app's scopes for a test; afterwards it is live again with its seeded scopes."""

    def choose(*chosen: str) -> None:
        set_app_scopes(migrator, APP, chosen)

    yield choose
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.clients SET revoked_at = NULL WHERE client_id = :c"),
                   {"c": APP})  # fmt: skip
    set_app_scopes(migrator, APP, TEST_APP_SCOPES)


class App:
    """One application's calls for one person."""

    def __init__(self, live: LiveReal, tokens: Tokens, user: str) -> None:
        self.root = live.url.rsplit("/mcp", 1)[0]
        self.base = self.root + "/api/v1"
        self.token = tokens.password(APP, user)

    def request(self, method: str, path: str, body: Any = None, *, token: str | None = None,
                headers: dict[str, str] | None = None, content: bytes | None = None,
                ) -> httpx2.Response:  # fmt: skip
        sent = {"Authorization": f"Bearer {token if token is not None else self.token}",
                **(headers or {})}  # fmt: skip
        for _ in range(50):
            with httpx2.Client(timeout=30) as http:
                response = http.request(
                    method,
                    self.base + path,
                    headers=sent,
                    json=body if content is None else None,
                    content=content,
                )
            if response.status_code != 429:
                return response
            time.sleep(0.2)
        return response

    def get(self, path: str) -> httpx2.Response:
        return self.request("GET", path)


def outcome(response: httpx2.Response) -> str:
    if response.status_code == 200:
        return "OK"
    assert response.status_code < 500 or response.json() != {}, response.text
    return str(response.json()["error"]).upper()


def mcp_outcome(result: dict[str, Any]) -> str:
    return "OK" if not result.get("isError") else str(result["structuredContent"]["code"])


def test_the_api_is_off_unless_switched_on(live_real: LiveReal) -> None:
    root = live_real.url.rsplit("/mcp", 1)[0]
    assert httpx2.get(f"{root}/api/v1/capabilities").status_code == 404


def test_only_a_pel_api_bearer_token_signs_in(live: LiveReal, tokens: Tokens) -> None:
    app = App(live, tokens, "employee-a")
    assert app.get("/capabilities").status_code == 200
    with httpx2.Client(timeout=15) as http:
        bare = http.get(app.base + "/capabilities")
    assert bare.status_code == 401
    assert bare.headers["www-authenticate"].startswith("Bearer")
    for other in (tokens.password("pel-test-runner", "employee-a"),
                  tokens.password("pel-workspace-test", "employee-a"), "not-a-token"):  # fmt: skip
        assert app.request("GET", "/capabilities", token=other).status_code == 401
    in_query = app.request("GET", f"/capabilities?access_token={app.token}")
    assert in_query.status_code == 401
    assert bare.headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in bare.headers


def test_capabilities_are_what_mcp_shows_narrowed_by_the_app_scopes(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    for user in ("analyst-a", "employee-a"):
        app = App(live, tokens, user)
        everything = mcp_tools(live, tokens.password("pel-test-runner", user))
        scopes(*EVERY_SCOPE)
        wide = {t["name"] for t in app.get("/capabilities").json()["tools"]}
        assert wide == everything, user
        scopes(*TEST_APP_SCOPES)
        narrow = app.get("/capabilities").json()["tools"]
        assert {t["name"] for t in narrow} < everything
        assert all(t["kind"] == "read" for t in narrow)
        assert all(set(t) >= {"input_schema", "output_schema", "group"} for t in narrow)


def test_every_resource_route_ends_as_its_tool_does_over_mcp(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    scopes(*EVERY_SCOPE)
    for user in ("analyst-a", "employee-a", "hr-admin-a"):
        app = App(live, tokens, user)
        token = tokens.password("pel-test-runner", user)
        for route in ROUTES:
            path = route.path.replace("{artifact_id:str}", "art-" + "0" * 32).replace(
                "{job_id:str}", "job-" + "0" * 32)  # fmt: skip
            arguments: dict[str, Any] = {
                a: ("art-" if a == "artifact_id" else "job-") + "0" * 32 for a in route.path_args
            }
            body = {"unexpected": "AP2"} if route.body else None
            if body:
                arguments = body
            tool = route.tool if isinstance(route.tool, str) else route.tool(arguments)
            over_api = outcome(app.request(route.method, "/" + path, body))
            over_mcp = mcp_outcome(live.call(token, tool, arguments))
            assert over_api == over_mcp, (user, route.method, route.path, over_api, over_mcp)


def test_files_show_details_only_and_writing_needs_the_write_scope(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    app = App(live, tokens, "employee-a")
    note = f"Synthetic AP2 note {secrets.token_hex(6)}."
    upload = {"media_type": "text/plain", "label": "L2",
              "content_base64": base64.b64encode(note.encode()).decode()}  # fmt: skip
    assert app.get("/artifacts").status_code == 200
    refused = app.request("POST", "/artifacts", upload)
    assert (refused.status_code, refused.json()) == (403, {"error": "policy_denied"})
    scopes(*TEST_APP_SCOPES, "private_files:write")
    stored = app.request("POST", "/artifacts", upload)
    assert stored.status_code == 200, stored.text
    artifact = stored.json()["artifact_id"]
    listed = app.get("/artifacts")
    assert artifact in {a["artifact_id"] for a in listed.json()["artifacts"]}
    assert note not in listed.text  # contents open in the managed viewer only
    assert app.request("DELETE", f"/artifacts/{artifact}").status_code == 200
    assert app.request("DELETE", f"/artifacts/{artifact}").status_code in {403, 404}


def test_jobs_follow_the_person_and_idempotency_keys_are_honoured_or_refused(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    scopes("jobs:read", "jobs:write", "self_service:read", "private_files:read")
    app = App(live, tokens, "employee-a")
    key = {"Idempotency-Key": f"ap2-{secrets.token_hex(8)}"}
    task = {"duration_ms": 30000, "value": secrets.randbelow(1000)}
    first = app.request("POST", "/tools/submit_mock_task", task, headers=key)
    assert first.status_code == 200, first.text
    again = app.request("POST", "/tools/submit_mock_task", task, headers=key)
    assert again.json()["job_id"] == first.json()["job_id"]
    job = first.json()["job_id"]
    assert job in {j["job_id"] for j in app.get("/jobs").json()["jobs"]}
    assert app.get(f"/jobs/{job}").json()["job_id"] == job
    assert app.request("POST", f"/jobs/{job}/cancel").status_code == 200
    assert app.get(f"/jobs/{job}/result").status_code in {409, 410}
    unsupported = app.request("POST", "/tools/list_artifacts", {}, headers=key)
    assert (unsupported.status_code, unsupported.json()) == (
        422, {"error": "idempotency_not_supported"})  # fmt: skip
    bad = app.request("POST", "/tools/submit_mock_task", task, headers={"Idempotency-Key": "x"})
    assert bad.status_code == 422
    stranger = App(live, tokens, "analyst-a")
    scopes("jobs:read", "jobs:write", "self_service:read")
    assert stranger.get(f"/jobs/{job}").status_code in {403, 404}  # someone else's: none


def test_abuse_is_refused_with_a_4xx_and_never_fails_the_server(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    scopes(*EVERY_SCOPE)
    app = App(live, tokens, "employee-a")
    deep = b"[" * 100_000 + b"]" * 100_000
    json_type = {"Content-Type": "application/json"}
    cases = [
        ("deep JSON", app.request("POST", "/graphs/answer", content=deep, headers=json_type), {422}),
        ("a list", app.request("POST", "/graphs/answer", content=b"[]", headers=json_type), {422}),
        ("NUL", app.request("POST", "/graphs/answer", {"question": "a\u0000"}), {422}),
        ("NUL in a path", app.get("/jobs/job-%00"), {422}),
        ("an unknown query", app.get("/jobs?state=queued&x=1"), {422}),
        ("a body on GET", app.request("GET", "/jobs", content=b'{"state": "x"}'), {422}),
        ("an unregistered tool", app.request("POST", "/tools/issue_grant", {}), {403}),
        ("traversal", app.request("POST", "/tools/..%2F..%2Fmcp", {}), {403, 404}),
        ("a foreign Host", app.request("GET", "/capabilities", headers={"Host": "evil.example"}),
         {400}),
        ("a preflight", app.request("OPTIONS", "/capabilities",
                                    headers={"Origin": "https://evil.example",
                                             "Access-Control-Request-Method": "POST"}), {401, 405}),
    ]  # fmt: skip
    for label, response, expected in cases:
        assert response.status_code in expected, (label, response.status_code, response.text)
        assert "access-control-allow-origin" not in response.headers, label
    host, port = app.root.removeprefix("http://").split(":")
    head = (f"POST /api/v1/artifacts HTTP/1.1\r\nHost: {host}:{port}\r\n"
            f"Authorization: Bearer {app.token}\r\nContent-Type: application/json\r\n"
            "Content-Length: 50000000\r\nConnection: close\r\n\r\n{")  # fmt: skip
    with socket.create_connection((host, int(port)), timeout=10) as conn:
        conn.sendall(head.encode())
        started = time.monotonic()
        assert conn.recv(4096).decode(errors="replace").startswith("HTTP/1.1 413")
    assert time.monotonic() - started < 5
    assert app.get("/capabilities").status_code == 200


def test_a_revoked_app_and_a_narrowed_app_change_on_the_next_request(
    live: LiveReal, tokens: Tokens, scopes: Any, migrator: Engine
) -> None:
    app = App(live, tokens, "employee-a")
    assert app.get("/artifacts").status_code == 200
    scopes("jobs:read")
    assert app.get("/artifacts").status_code == 403
    assert revoke_app(migrator, APP)
    assert app.get("/jobs").status_code == 401  # the same token, refused at once


def test_access_requests_and_approvals_are_the_persons_own(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    scopes("self_service:read", "access_requests:read", "access_requests:write")
    app = App(live, tokens, "employee-a")
    assert app.get("/approvals").status_code == 200
    assert app.get("/access-requests").status_code == 200
    assert app.request("POST", "/access-requests", {"purpose": "x"}).status_code == 422
