"""W6 workspace validation against the real stack (PRODUCT_COMPLETION_REQUIREMENTS section 11).

The workspace is checked as a whole: several people and several browser sessions (devices) at once,
expired sessions, revoked permissions, concurrent jobs, resource limits and invalid or malicious
requests. Throughout, the workspace and an MCP host must answer under the same execution policies:
the relay and the MCP endpoint reach the same ``GatewayService.call``, so for the same person and
arguments they must end in the same outcome code.
"""

from __future__ import annotations

import base64
import secrets
import socket
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.media import DOCX
from pel_core.settings import Settings
from pel_core.web.session import ABSOLUTE_SECONDS, IDLE_SECONDS
from pel_core.workspace.app import WORKSPACE_TOOLS
from tests.doctools import docx
from tests.services.conftest import LiveReal, Tokens
from tests.services.test_p4_generate_text import FakeOllama
from tests.services.test_p45_ask import FakePlanner
from tests.services.test_w1_workspace import Person, mcp_tools
from tests.services.test_w2_conversations import live as w2_live

pytestmark = pytest.mark.services
PEOPLE = ("analyst-a", "employee-a", "hr-admin-a")


@pytest.fixture
def live(real_settings: Settings, tmp_path: Path) -> Iterator[LiveReal]:
    """The workspace with chat and documents on; the models are W2's scripted stand-ins, so no
    GPU is used."""
    w2 = w2_live.__wrapped__(  # type: ignore[attr-defined]
        real_settings.model_copy(update={"enable_documents": True}), FakePlanner(), FakeOllama(),
        tmp_path,
    )  # fmt: skip
    yield from w2


def relay(person: Person, name: str, arguments: Any = None, **kw: Any) -> httpx2.Response:
    """One relayed call; waits out the session's own request budget (429) instead of failing."""
    for _ in range(50):
        response = person.request("POST", f"/api/v1/tools/{name}",
                                  {} if arguments is None else arguments, **kw)  # fmt: skip
        if response.status_code != 429:
            return response
        time.sleep(0.2)
    return response


def relay_outcome(response: httpx2.Response) -> str:
    if response.status_code == 200:
        return "OK"
    assert response.status_code < 500 or response.json() != {}, response.text
    return str(response.json()["error"]).upper()


def mcp_outcome(result: dict[str, Any]) -> str:
    if not result.get("isError"):
        return "OK"
    return str(result["structuredContent"]["code"])


def text_artifact(person: Person, media_type: str = "text/plain") -> str:
    note = f"Synthetic W6 note {secrets.token_hex(8)}."
    content = docx([(note, None)]) if media_type == DOCX else note.encode()
    stored = relay(person, "store_artifact", {
        "media_type": media_type, "label": "L2",
        "content_base64": base64.b64encode(content).decode()})  # fmt: skip
    assert stored.status_code == 200, stored.text
    return str(stored.json()["artifact_id"])


def shifted(store: Any, seconds: float) -> Callable[[], None]:
    """Move a session store's clock forward; returns the function that puts it back."""
    real = store.monotonic
    store.monotonic = lambda: real() + seconds

    def restore() -> None:
        store.monotonic = real

    return restore


# --- the same policies as MCP --------------------------------------------------------------------


def test_every_relayed_tool_ends_as_it_would_over_mcp(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    """For each person and each tool the workspace may relay, empty arguments and one invalid
    argument end in the same outcome over the relay and over MCP: allowed, refused by policy,
    refused as invalid, or not installed. Nothing the relay answers is wider than MCP."""
    for user in PEOPLE:
        person = Person(live, identities, user)
        token = tokens.password("pel-test-runner", user)
        visible = mcp_tools(live, token)
        shown = {t["name"] for t in person.get("/api/v1/capabilities").json()["tools"]}
        assert shown == visible, user
        for name in sorted(WORKSPACE_TOOLS):
            for arguments in ({}, {"unexpected": "W6"}):
                if name == "store_artifact" and not arguments:
                    continue  # empty is invalid on both; covered by the second case
                over_relay = relay_outcome(relay(person, name, arguments))
                over_mcp = mcp_outcome(live.call(token, name, arguments))
                assert over_relay == over_mcp, (user, name, arguments, over_relay, over_mcp)
                if name not in visible:
                    assert over_relay == "POLICY_DENIED", (user, name)


def test_invalid_text_is_refused_alike_over_mcp_and_the_workspace(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    """A NUL character can never be stored by PostgreSQL. It is refused as invalid input at the
    gateway, for MCP and the workspace alike, and never ends as an internal error (W6)."""
    person = Person(live, identities, "employee-a")
    token = tokens.password("pel-test-runner", "employee-a")
    search = {"query": "Synthetic\u0000question", "wait_seconds": 0}
    assert relay_outcome(relay(person, "search_documents", search)) == "INVALID_SCHEMA"
    assert mcp_outcome(live.call(token, "search_documents", search)) == "INVALID_SCHEMA"
    prompt = {"prompt": "Synthetic\u0000prompt", "max_tokens": 16, "wait_seconds": 0}
    assert mcp_outcome(live.call(token, "generate_text", prompt)) == "INVALID_SCHEMA"


def test_one_job_limit_covers_the_person_on_every_channel(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], real_settings: Settings
) -> None:
    """Concurrent jobs: the per-person limit counts MCP and the workspace together, holds under
    parallel submits from both, and frees a place once a job ends."""
    person = Person(live, identities, "employee-a")
    token = tokens.password("pel-test-runner", "employee-a")
    artifacts = [text_artifact(person, DOCX) for _ in range(6)]
    running: list[str] = []
    try:
        for i in range(real_settings.job_limit_per_user):
            out = live.call(token, "submit_mock_task", {"duration_ms": 60000, "value": 9000 + i})
            assert not out.get("isError"), out
            running.append(out["structuredContent"]["job_id"])

        def over_relay(artifact: str) -> str:
            return relay_outcome(
                relay(person, "analyze_document", {"artifact_id": artifact, "wait_seconds": 0})
            )

        def over_mcp(artifact: str) -> str:
            return mcp_outcome(
                live.call(token, "analyze_document", {"artifact_id": artifact, "wait_seconds": 0})
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(over_relay, artifacts[:3])) + list(
                pool.map(over_mcp, artifacts[3:])
            )
        assert outcomes == ["RESOURCE_QUEUED"] * 6, outcomes
        live.call(token, "cancel_job", {"job_id": running.pop()})
        deadline = time.monotonic() + 30
        while (outcome := over_relay(artifacts[0])) == "RESOURCE_QUEUED":
            assert time.monotonic() < deadline, "the canceled job never freed its place"
            time.sleep(0.5)
        assert outcome == "OK"
    finally:
        for job in running:
            live.call(token, "cancel_job", {"job_id": job})
        for artifact in artifacts:
            relay(person, "delete_artifact", {"artifact_id": artifact})


# --- people, devices and sessions ----------------------------------------------------------------


def test_several_people_and_devices_at_once_see_only_their_own(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    """Two people, one of them on two browsers (a Mac and a phone), work in parallel: nothing
    fails, and each sees exactly their own conversations and files, on every one of their own
    browsers."""
    mac = Person(live, identities, "analyst-a")
    phone = Person(live, identities, "analyst-a")
    colleague = Person(live, identities, "employee-a")
    tag = secrets.token_hex(4)

    def work(person: Person, label: str) -> tuple[list[str], list[str], list[int]]:
        made, files, codes = [], [], []
        for i in range(4):
            created = person.request("POST", "/api/v1/conversations",
                                     {"title": f"W6 {tag} {label} {i}"})  # fmt: skip
            codes.append(created.status_code)
            if created.status_code == 201:
                made.append(created.json()["id"])
            files.append(text_artifact(person))
            codes.append(person.get("/api/v1/conversations").status_code)
            codes.append(relay(person, "list_artifacts").status_code)
        return made, files, codes

    jobs = [(mac, "mac"), (phone, "phone"), (colleague, "colleague")]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda pair: work(*pair), jobs))
    try:
        for _, _, codes in results:
            assert all(code in {200, 201} for code in codes), codes
        analyst = set(results[0][0]) | set(results[1][0])
        employee = set(results[2][0])
        for browser in (mac, phone):
            listed = browser.get(f"/api/v1/conversations?q=W6%20{tag}").json()["conversations"]
            assert {c["id"] for c in listed} == analyst
            files = {a["artifact_id"] for a in relay(browser, "list_artifacts").json()["artifacts"]}
            assert set(results[0][1]) | set(results[1][1]) <= files
            assert not set(results[2][1]) & files
        listed = colleague.get(f"/api/v1/conversations?q=W6%20{tag}").json()["conversations"]
        assert {c["id"] for c in listed} == employee
        for cid in employee:  # someone else's conversation looks like none, for every method
            assert mac.get(f"/api/v1/conversations/{cid}").status_code == 404
            assert mac.request("DELETE", f"/api/v1/conversations/{cid}").status_code == 404
            assert mac.request("PATCH", f"/api/v1/conversations/{cid}",
                               {"title": "taken"}).status_code == 404  # fmt: skip
    finally:
        for (person, _), (made, kept, _) in zip(jobs, results, strict=True):
            for cid in made:
                person.request("DELETE", f"/api/v1/conversations/{cid}")
            for artifact in kept:
                relay(person, "delete_artifact", {"artifact_id": artifact})


def test_an_idle_session_expires_and_the_next_sign_in_finds_the_persons_work(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    person = Person(live, identities, "employee-a")
    made = person.request("POST", "/api/v1/conversations", {"title": "W6 survives expiry"})
    assert made.status_code == 201
    cid = made.json()["id"]
    restore = shifted(person.store, IDLE_SECONDS + 5)
    try:
        assert person.get("/api/v1/session").status_code == 401
        assert person.request("POST", "/api/v1/conversations", {"title": "x"}).status_code == 401
        assert relay(person, "list_my_jobs").status_code == 401
    finally:
        restore()
    assert person.get("/api/v1/session").status_code == 401  # it stays ended
    again = Person(live, identities, "employee-a")  # a new sign-in on the same device
    assert again.get(f"/api/v1/conversations/{cid}").status_code == 200
    assert again.request("DELETE", f"/api/v1/conversations/{cid}").status_code == 200


def test_a_session_ends_after_eight_hours_even_while_in_use(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    person = Person(live, identities, "employee-a")
    assert person.session is not None
    step = IDLE_SECONDS - 60
    real = person.store.monotonic

    def at(offset: float) -> Callable[[], float]:
        return lambda: real() + offset

    elapsed = 0.0
    try:
        while elapsed + step < ABSOLUTE_SECONDS:  # never idle, always within the absolute limit
            elapsed += step
            person.store.monotonic = at(elapsed)
            person.session.access_expires = float("inf")  # keep the token itself out of this
            assert person.get("/api/v1/session").status_code == 200, elapsed
        person.store.monotonic = at(ABSOLUTE_SECONDS + 1)
        assert person.get("/api/v1/session").status_code == 401
    finally:
        person.store.monotonic = real


def test_a_session_whose_keycloak_sign_in_ended_cannot_refresh_and_ends(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    person = Person(live, identities, "employee-a")
    assert person.session is not None
    person.session.access_expires = 0.0  # the access token has expired
    person.session.refresh_token = secrets.token_urlsafe(24)  # Keycloak will not renew it
    assert person.get("/api/v1/capabilities").status_code == 401
    assert person.get("/api/v1/capabilities").status_code == 401  # the session is gone


def test_a_removed_role_takes_its_tools_away_at_once_on_both_channels(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    person = Person(live, identities, "employee-a")
    token = tokens.password("pel-test-runner", "employee-a")
    before = person.get("/api/v1/session").json()["sections"]
    assert "chat" in before
    with migrator.begin() as db:
        db.execute(text("DELETE FROM pel.user_roles WHERE user_id = 'user-employee-a' "
                        "AND role = 'employee'"))  # fmt: skip
    try:
        session = person.get("/api/v1/session")
        if session.status_code == 200:  # still signed in, with nothing of the role left
            assert "chat" not in session.json()["sections"]
            shown = {t["name"] for t in person.get("/api/v1/capabilities").json()["tools"]}
            assert shown == mcp_tools(live, token)
        else:
            assert session.status_code in {401, 403}
        refused = relay(person, "list_artifacts")
        assert refused.status_code in {401, 403}
        assert mcp_outcome(live.call(token, "list_artifacts", {})) == "POLICY_DENIED"
        assert person.request("POST", "/api/v1/conversations",
                              {"title": "W6 no role"}).status_code in {401, 403}  # fmt: skip
    finally:
        with migrator.begin() as db:
            db.execute(text("INSERT INTO pel.user_roles (user_id, role) VALUES "
                            "('user-employee-a', 'employee') ON CONFLICT DO NOTHING"))  # fmt: skip
    assert relay(person, "list_artifacts").status_code == 200  # back at once, same session


def test_a_deactivated_person_is_signed_out_everywhere_at_once(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    mac, phone = Person(live, identities, "employee-a"), Person(live, identities, "employee-a")
    token = tokens.password("pel-test-runner", "employee-a")
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.users SET active = false WHERE id = 'user-employee-a'"))
    try:
        for browser in (mac, phone):
            assert browser.get("/api/v1/session").status_code in {401, 403}
            assert relay(browser, "list_artifacts").status_code in {401, 403}
        assert live.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                         token).status_code in {401, 403}  # fmt: skip
    finally:
        with migrator.begin() as db:
            db.execute(text("UPDATE pel.users SET active = true WHERE id = 'user-employee-a'"))


# --- invalid, malicious and oversized requests ---------------------------------------------------


def raw(person: Person, method: str, path: str, body: bytes,
        headers: dict[str, str | bytes] | None = None,
        cookie: str | None = None) -> httpx2.Response:  # fmt: skip
    sent: dict[str, str | bytes] = {"Cookie": person.cookie if cookie is None else cookie, "Origin": person.origin,
            "Content-Type": "application/json"}  # fmt: skip
    if person.session is not None:
        sent["X-PEL-CSRF"] = person.session.csrf
    sent.update(headers or {})
    encoded = [(k.encode(), v if isinstance(v, bytes) else v.encode("latin-1"))
               for k, v in sent.items()]  # fmt: skip
    with httpx2.Client(timeout=30) as http:
        return http.request(method, person.base + path, headers=encoded, content=body)


def test_invalid_and_malicious_requests_are_refused_and_never_fail_the_server(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    person = Person(live, identities, "employee-a")
    other = Person(live, identities, "analyst-a")
    assert other.session is not None
    deep = b"[" * 100_000 + b"]" * 100_000
    cases: list[tuple[str, httpx2.Response, set[int]]] = [
        ("deep JSON to the relay", raw(person, "POST", "/api/v1/tools/list_artifacts", deep), {422}),
        ("deep JSON to chat", raw(person, "POST", "/api/v1/conversations",
                                  b'{"title":' + deep[:20_000] + b"}"), {413, 422}),
        ("a JSON list", raw(person, "POST", "/api/v1/tools/list_artifacts", b"[]"), {422}),
        ("not JSON", raw(person, "POST", "/api/v1/tools/list_artifacts", b"title=x",
                         {"Content-Type": "application/x-www-form-urlencoded"}), {422}),
        ("broken UTF-8", raw(person, "POST", "/api/v1/conversations", b'{"title":"\xff\xfe"}'),
         {422}),
        ("NUL in a title", raw(person, "POST", "/api/v1/conversations",
                               b'{"title":"W6\\u0000title"}'), {422}),
        ("NUL in a project name", raw(person, "POST", "/api/v1/projects",
                                      b'{"name":"W6\\u0000"}'), {403, 422}),
        ("NUL in a note", raw(person, "POST", "/api/v1/memory", b'{"body":"W6\\u0000"}'),
         {403, 422}),
        ("NUL in a message", raw(person, "POST", "/api/v1/preview",
                                 b'{"body":"W6\\u0000","mode":"text"}'), {422}),
        ("NUL in a search", person.get("/api/v1/conversations?q=W6%00x"), {200, 422}),
        ("NUL in an id", person.get("/api/v1/conversations/abc%00def"), {404, 422}),
        ("SQL in an id", person.get("/api/v1/conversations/1'%20OR%20'1'='1"), {404}),
        ("SQL in a search", person.get("/api/v1/conversations?q=%25'%20OR%201=1--"), {200}),
        ("a long id", person.get("/api/v1/conversations/" + "a" * 4000), {404, 414}),
        ("a bad page", person.get("/api/v1/conversations/abc?before=xyz"), {404, 422}),
        ("traversal in a tool", raw(person, "POST", "/api/v1/tools/..%2F..%2Fsession", b"{}"),
         {404}),
        ("an unknown tool", raw(person, "POST", "/api/v1/tools/issue_grant", b"{}"), {404}),
        ("someone's CSRF token", raw(person, "POST", "/api/v1/conversations", b"{}",
                                     {"X-PEL-CSRF": other.session.csrf}), {403}),
        ("a forged cookie", raw(person, "POST", "/api/v1/conversations", b"{}",
                                cookie="pel_workspace_session=" + "A" * 43), {401}),
        ("a foreign Host", raw(person, "GET", "/api/v1/session", b"",
                               {"Host": "evil.example"}), {400}),
        ("a non-ASCII session handle", raw(person, "DELETE", "/api/v1/sessions/%C3%A9t%C3%A9",
                                           b""), {404}),
        ("a non-ASCII CSRF token", raw(person, "POST", "/api/v1/conversations", b"{}",
                                       {"X-PEL-CSRF": "\u00e9t\u00e9".encode("latin-1")}),
         {403}),
        ("a non-ASCII sign-in state", raw(person, "GET", "/auth/callback?state=%C3%A9&code=x",
                                          b"", cookie="pel_workspace_state=abc"), {302, 400, 401}),
    ]  # fmt: skip
    for label, response, expected in cases:
        assert response.status_code in expected, (label, response.status_code, response.text)
    # The server is still fine afterwards.
    assert person.get("/api/v1/session").status_code == 200


def test_oversized_bodies_are_refused_before_they_are_read(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    """Resource exhaustion: a declared length over the limit is refused at once, and a streamed
    body is cut off as soon as it passes the limit, on every workspace write."""
    person = Person(live, identities, "employee-a")
    assert person.session is not None
    root = live.url.rsplit("/mcp", 1)[0]
    host, port = root.removeprefix("http://").split(":")
    for path, declared in (("/workspace/api/v1/tools/list_artifacts", 6_300_000),
                           ("/workspace/api/v1/conversations", 1_000_000_000),
                           ("/workspace/api/v1/preferences", 50_000)):  # fmt: skip
        method = "PUT" if path.endswith("preferences") else "POST"
        head = (f"{method} {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
                f"Cookie: {person.cookie}\r\nOrigin: {person.origin}\r\n"
                f"X-PEL-CSRF: {person.session.csrf}\r\nContent-Type: application/json\r\n"
                f"Content-Length: {declared}\r\nConnection: close\r\n\r\n")  # fmt: skip
        with socket.create_connection((host, int(port)), timeout=10) as conn:
            conn.sendall(head.encode() + b"{")  # one byte of the declared body, then wait
            started = time.monotonic()
            answer = conn.recv(4096).decode(errors="replace")
        assert answer.startswith("HTTP/1.1 413"), (path, answer[:80])
        assert time.monotonic() - started < 5, path  # answered without waiting for the body

    # A streamed body (no declared length) is cut off at the limit: the reader's own unit test
    # (tests/unit/test_w6_bodies.py) shows it stops reading; here, the answer and the server.
    def stream() -> Iterator[bytes]:
        yield b'{"title":"'
        for _ in range(16):
            yield b"a" * 1_048_576

    with httpx2.Client(timeout=30) as http:
        try:
            cut = http.post(person.base + "/api/v1/conversations", content=stream(), headers={
                "Cookie": person.cookie, "Origin": person.origin,
                "X-PEL-CSRF": person.session.csrf, "Content-Type": "application/json"})  # fmt: skip
            assert cut.status_code == 413
        except httpx2.TransportError:
            pass  # the server closed the connection while the client was still sending
    assert person.get("/api/v1/session").status_code == 200
