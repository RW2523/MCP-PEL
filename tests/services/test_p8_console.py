"""P8 operator console against the real stack: Keycloak tokens, the registry, Cedar, the
``pel_console`` database role and the audit chain. Sessions are opened from password-grant tokens
of the ``pel-console-test`` client (same audience and scope as the browser client); the browser
sign-in itself is tested in tests/browser."""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text
from starlette.testclient import TestClient

from pel_core.clock import utc_now
from pel_core.console.server import ConsoleServer, build_console
from pel_core.db.engine import make_engine
from pel_core.settings import Settings
from pel_core.web.session import SessionStore

pytestmark = pytest.mark.services

ORIGIN = "http://127.0.0.1:8766"
ACTIONS = ["console_status", "console_jobs", "console_audit", "console_approvals",
           "console_decide", "console_simulate", "console_registry", "console_revoke",
           "console_system", "console_alerts", "console_operate"]  # fmt: skip
READS = ["/api/v1/status", "/api/v1/jobs", "/api/v1/approvals", "/api/v1/audit"]


@pytest.fixture(scope="module")
def server(real_settings: Settings) -> Iterator[ConsoleServer]:
    built = build_console(real_settings, static_dir=None)
    yield built
    built.close()


def tokens_for(identities: dict[str, Any], user: str, client: str = "pel-console-test") -> Any:
    response = httpx2.post(
        identities["token_endpoint"],
        data={"grant_type": "password", "client_id": client,
              "client_secret": identities["clients"][client]["secret"], "username": user,
              "password": identities["passwords"][user], "scope": "openid"},
    )  # fmt: skip
    response.raise_for_status()
    return response.json()


class Browser:
    def __init__(self, server: ConsoleServer, identities: dict[str, Any], user: str,
                 client: str = "pel-console-test") -> None:  # fmt: skip
        self.store: SessionStore = server.console.sessions
        self.session = self.store.open_session(tokens_for(identities, user, client))
        self.http = TestClient(server.app, base_url=ORIGIN)
        if self.session is not None:
            self.http.cookies.set("pel_console_session", self.session.id)

    def post(self, path: str, body: Any, *, csrf: bool = True, origin: str = ORIGIN) -> Any:
        headers = {"origin": origin, "content-type": "application/json"}
        if csrf and self.session is not None:
            headers["x-pel-csrf"] = self.session.csrf
        return self.http.post(path, content=json.dumps(body), headers=headers)


def audit_count(engine: Engine, user: str, capability: str, outcome: str) -> int:
    with engine.connect() as db:
        return int(db.execute(text(
            "SELECT count(*) FROM pel.audit_events WHERE body_canonical LIKE :u "
            "AND body_canonical LIKE :c AND body_canonical LIKE :o"
        ), {"u": f'%"user_id":"{user}"%', "c": f'%"capability":"{capability}"%',
            "o": f'%"outcome":"{outcome}"%'}).scalar_one())  # fmt: skip


def new_approval(migrator: Engine, user: str, tenant: str = "tenant-synth-a") -> str:
    approval_id = f"apr-{secrets.token_hex(16)}"
    now = utc_now()
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.approvals (id, tenant_id, user_id, plan_digest, scope, requested_at, "
            "expires_at) VALUES (:id, :t, :u, :d, CAST(:s AS jsonb), :now, :until)"
        ), {"id": approval_id, "t": tenant, "u": user, "d": secrets.token_hex(32),
            "s": json.dumps({"workflow": "department_brief_reviewed_v1"}), "now": now,
            "until": now + timedelta(minutes=30)})  # fmt: skip
    return approval_id


def test_nothing_without_a_session(server: ConsoleServer) -> None:
    http = TestClient(server.app, base_url=ORIGIN)
    assert http.get("/api/v1/session").status_code == 401
    for path in READS:
        assert http.get(path).status_code == 401, path
    response = http.post("/api/v1/policy/simulate", json={})
    assert response.status_code == 401


def test_the_operator_gets_every_console_action(
    server: ConsoleServer, identities: dict[str, Any]
) -> None:
    operator = Browser(server, identities, "operator-a")
    body = operator.http.get("/api/v1/session").json()
    assert body["roles"] == ["pel_operator"]
    assert body["allowed"] == ACTIONS
    for path in READS:
        response = operator.http.get(path)
        assert response.status_code == 200, path
        assert response.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_people_with_data_roles_get_no_console_action(
    server: ConsoleServer, identities: dict[str, Any], app_engine: Engine
) -> None:
    analyst = Browser(server, identities, "analyst-a")
    assert analyst.http.get("/api/v1/session").json()["allowed"] == []
    before = audit_count(app_engine, "user-analyst-a", "console_jobs", "denied")
    for path in READS:
        assert analyst.http.get(path).status_code == 403, path
    assert audit_count(app_engine, "user-analyst-a", "console_jobs", "denied") == before + 1


def test_a_gateway_token_does_not_open_a_console_session(
    server: ConsoleServer, identities: dict[str, Any]
) -> None:
    gateway_tokens = tokens_for(identities, "operator-a", "pel-test-runner")
    assert server.console.sessions.open_session(gateway_tokens) is None


def test_job_metadata_only_and_only_this_tenant(
    server: ConsoleServer, identities: dict[str, Any], migrator: Engine
) -> None:
    operator = Browser(server, identities, "operator-a")
    jobs = operator.http.get("/api/v1/jobs").json()["jobs"]
    for job in jobs:
        assert set(job) == {
            "job_id",
            "user_id",
            "agent_id",
            "capability",
            "pool",
            "priority",
            "state",
            "attempts",
            "error_code",
            "created_at",
            "updated_at",
        }  # fmt: skip  (E2 added pool and priority)
    with migrator.connect() as db:
        tenant_b = set(db.execute(text(
            "SELECT id FROM pel.jobs WHERE tenant_id = 'tenant-synth-b'")).scalars())  # fmt: skip
    assert not tenant_b & {j["job_id"] for j in jobs}


def test_status_is_measured(server: ConsoleServer, identities: dict[str, Any]) -> None:
    status = Browser(server, identities, "operator-a").http.get("/api/v1/status").json()
    memory = status["host_memory"]
    assert 0 < memory["available_mib"] <= memory["total_mib"]
    assert status["measured_at"]


def test_an_operator_decides_an_approval_once_and_it_is_audited(
    server: ConsoleServer, identities: dict[str, Any], migrator: Engine, app_engine: Engine
) -> None:
    approval = new_approval(migrator, "user-analyst-a")
    operator = Browser(server, identities, "operator-a")
    listed = {
        a["approval_id"]: a for a in operator.http.get("/api/v1/approvals").json()["approvals"]
    }
    assert listed[approval]["pending"] is True
    before = audit_count(app_engine, "user-operator-a", "console_decide", "allowed")
    response = operator.post(f"/api/v1/approvals/{approval}/decision", {"decision": "approved"})
    assert response.status_code == 200, response.text
    with migrator.connect() as db:
        row = db.execute(text("SELECT decision, decided_by FROM pel.approvals WHERE id = :i"),
                         {"i": approval}).one()  # fmt: skip
    assert (row.decision, row.decided_by) == ("approved", "user-operator-a")
    assert audit_count(app_engine, "user-operator-a", "console_decide", "allowed") == before + 1
    again = operator.post(f"/api/v1/approvals/{approval}/decision", {"decision": "denied"})
    assert again.status_code == 409


def test_no_self_approval_and_no_other_tenant(
    server: ConsoleServer, identities: dict[str, Any], migrator: Engine
) -> None:
    operator = Browser(server, identities, "operator-a")
    own = new_approval(migrator, "user-operator-a")
    assert operator.post(f"/api/v1/approvals/{own}/decision",
                         {"decision": "approved"}).status_code == 403  # fmt: skip
    other_tenant = new_approval(migrator, "user-analyst-b", "tenant-synth-b")
    assert operator.post(f"/api/v1/approvals/{other_tenant}/decision",
                         {"decision": "approved"}).status_code == 404  # fmt: skip
    listed = {a["approval_id"] for a in operator.http.get("/api/v1/approvals").json()["approvals"]}
    assert other_tenant not in listed
    with migrator.connect() as db:
        decided = db.execute(text(
            "SELECT count(*) FROM pel.approvals WHERE id IN (:a, :b) AND decision IS NOT NULL"
        ), {"a": own, "b": other_tenant}).scalar_one()  # fmt: skip
    assert decided == 0


@pytest.mark.parametrize(("csrf", "origin"), [(False, ORIGIN), (True, "http://evil.example"),
                                              (True, "null")])  # fmt: skip
def test_writes_need_the_csrf_token_and_our_origin(
    server: ConsoleServer, identities: dict[str, Any], migrator: Engine, csrf: bool, origin: str
) -> None:
    approval = new_approval(migrator, "user-analyst-a")
    operator = Browser(server, identities, "operator-a")
    response = operator.post(f"/api/v1/approvals/{approval}/decision", {"decision": "approved"},
                             csrf=csrf, origin=origin)  # fmt: skip
    assert response.status_code == 403
    assert response.json() == {"error": "csrf"}


def test_the_playground_simulates_and_changes_nothing(
    server: ConsoleServer, identities: dict[str, Any], app_engine: Engine, migrator: Engine
) -> None:
    operator = Browser(server, identities, "operator-a")
    with migrator.connect() as db:
        counts = db.execute(text(
            "SELECT (SELECT count(*) FROM pel.audit_events), (SELECT count(*) FROM pel.approvals), "
            "(SELECT count(*) FROM pel.disclosure_events)")).one()  # fmt: skip
    allowed = operator.post("/api/v1/policy/simulate", {
        "check": "allow_release", "capability": "compute_privately",
        "roles": ["financial_analyst"], "purpose": "financial_reporting",
        "resource": "finance_db", "release_format": "aggregate"}).json()  # fmt: skip
    assert allowed == {"simulated": True, "allowed": True, "reason": allowed["reason"],
                       "policy_id": "financial_reporting_v1",
                       "policy_version": allowed["policy_version"]}  # fmt: skip
    for question in (
        {"check": "allow_execution", "capability": "compute_privately", "roles": ["pel_operator"]},
        {"check": "allow_execution", "capability": "compute_privately",
         "roles": ["financial_analyst"], "device_enrolled": False},
        {"check": "allow_artifact_access", "capability": "view_artifact", "roles": ["employee"]},
        {"check": "authorize_read", "capability": "compute_privately",
         "roles": ["external_agent"], "agent": True, "sponsor_roles": ["financial_analyst"],
         "resource": "finance_db",
         "operation": "average", "purpose": "financial_reporting"},
    ):  # fmt: skip
        assert operator.post("/api/v1/policy/simulate", question).json()["allowed"] is False
    with migrator.connect() as db:
        after = db.execute(text(
            "SELECT (SELECT count(*) FROM pel.audit_events), (SELECT count(*) FROM pel.approvals), "
            "(SELECT count(*) FROM pel.disclosure_events)")).one()  # fmt: skip
    assert tuple(after) == tuple(counts)
    bad = operator.post("/api/v1/policy/simulate", {"check": "allow_execution",
                                                    "capability": "x; DROP TABLE", "roles": []})  # fmt: skip
    assert bad.status_code == 400


def test_a_role_removed_mid_session_applies_at_once(
    server: ConsoleServer, identities: dict[str, Any], migrator: Engine
) -> None:
    operator = Browser(server, identities, "operator-a")
    assert operator.http.get("/api/v1/status").status_code == 200
    with migrator.begin() as db:
        db.execute(text("DELETE FROM pel.user_roles WHERE user_id = 'user-operator-a'"))
    try:
        assert operator.http.get("/api/v1/status").status_code == 403
    finally:
        with migrator.begin() as db:
            db.execute(text("INSERT INTO pel.user_roles (user_id, role) "
                            "VALUES ('user-operator-a', 'pel_operator') ON CONFLICT DO NOTHING"))  # fmt: skip
    assert operator.http.get("/api/v1/status").status_code == 200


def test_an_expired_token_is_refreshed_and_an_idle_session_refused(
    server: ConsoleServer, identities: dict[str, Any]
) -> None:
    # Keycloak binds a refresh token to the client it was issued to, so this store refreshes
    # through the test client (the browser client refreshes its own the same way).
    live = server.console.sessions
    oidc = replace(live.oidc, client_id="pel-console-test",
                   client_secret=identities["clients"]["pel-console-test"]["secret"])  # fmt: skip
    store = SessionStore(oidc, live.verifier, live.resolver)
    session = store.open_session(tokens_for(identities, "operator-a"))
    assert session is not None
    first = session.access_token
    session.access_expires = 0  # the access token "expired"
    found = store.identify(session.id)
    assert found is not None
    assert session.access_token != first  # refreshed at Keycloak
    assert found[1].user_id == "user-operator-a"
    session.last_seen -= 16 * 60  # idle for more than 15 minutes
    assert store.identify(session.id) is None
    assert store.identify(session.id) is None  # and gone


def test_a_refresh_token_from_another_client_is_refused(
    server: ConsoleServer, identities: dict[str, Any]
) -> None:
    operator = Browser(server, identities, "operator-a")
    assert operator.session is not None
    operator.session.access_expires = 0
    assert operator.http.get("/api/v1/status").status_code == 401


def test_the_console_role_holds_no_data_authority(real_settings: Settings) -> None:
    engine = make_engine(real_settings, "console", pool_size=1)
    forbidden = [
        "SELECT request FROM pel.jobs LIMIT 1", "SELECT result FROM pel.jobs LIMIT 1",
        "SELECT count(*) FROM finance.employees", "SELECT count(*) FROM pel.release_receipts",
        "SELECT count(*) FROM pel.disclosure_events", "SELECT count(*) FROM pel.artifacts",
        "INSERT INTO pel.approvals (id) VALUES ('apr-x')",
        "UPDATE pel.approvals SET used_at = now() WHERE false",
        "DELETE FROM pel.audit_events WHERE false", "UPDATE pel.audit_events SET hash = hash",
        "UPDATE pel.user_roles SET role = role WHERE false",
        # R31: it may revoke (set revoked_at) but never grant, enrol or change who someone is.
        "INSERT INTO pel.grants (id) VALUES ('grant-x')",
        "UPDATE pel.grants SET expires_at = expires_at WHERE false",
        "UPDATE pel.clients SET enrolled = true WHERE false",
        "INSERT INTO pel.user_roles (user_id, role) VALUES ('x', 'x')",
        "UPDATE pel.users SET active = true WHERE false",
    ]  # fmt: skip
    try:
        for statement in forbidden:
            with pytest.raises(Exception, match="permission denied"), engine.begin() as db:
                db.execute(text(statement))
    finally:
        engine.dispose()


def test_the_console_listens_on_its_own_hosts_only(server: ConsoleServer) -> None:
    http = TestClient(server.app, base_url="http://evil.example")
    assert http.get("/api/v1/session").status_code == 400


def test_agent_simulations_use_the_sponsors_roles(
    server: ConsoleServer, identities: dict[str, Any]
) -> None:
    """Stabilization R08: an agent simulation used to carry no sponsor roles, so the sponsor never
    matched a permit and every agent simulation was denied, unlike the gateway."""
    operator = Browser(server, identities, "operator-a")
    discovery = {"check": "allow_execution", "capability": "list_capabilities",
                 "roles": ["external_agent"], "agent": True}  # fmt: skip
    allowed = operator.post("/api/v1/policy/simulate",
                            {**discovery, "sponsor_roles": ["financial_analyst"]}).json()  # fmt: skip
    assert allowed["allowed"] is True  # both the agent and its sponsor may discover
    narrower = operator.post("/api/v1/policy/simulate",
                             {**discovery, "sponsor_roles": ["pel_operator"]}).json()  # fmt: skip
    assert narrower["allowed"] is False  # never more than the sponsor may do
    # Data stays closed to agents whatever the sponsor holds (baseline forbid).
    data = operator.post("/api/v1/policy/simulate", {
        "check": "authorize_effect", "capability": "store_artifact", "roles": ["employee"],
        "agent": True, "sponsor_roles": ["employee"]}).json()  # fmt: skip
    assert data["allowed"] is False
    missing = operator.post("/api/v1/policy/simulate", discovery)
    assert missing.status_code == 400  # an agent simulation must name its sponsor's roles
    person = operator.post("/api/v1/policy/simulate", {
        "check": "allow_execution", "capability": "list_capabilities", "roles": ["employee"],
        "sponsor_roles": ["employee"]})  # fmt: skip
    assert person.status_code == 400


def test_the_audit_view_reads_only_new_rows_between_full_checks(
    server: ConsoleServer, identities: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stabilization R24: the view used to read and verify the whole chain on every request."""
    from pel_core.audit.postgres import read_chain as real
    from pel_core.console import app as console_app

    reads: list[int | None] = []

    def spy(engine: Any, after_seq: int | None = None) -> Any:
        reads.append(after_seq)
        return real(engine, after_seq=after_seq)

    monkeypatch.setattr(console_app, "read_chain", spy)
    server.console._audit_verified = None
    operator = Browser(server, identities, "operator-a")
    first = operator.http.get("/api/v1/audit").json()
    second = operator.http.get("/api/v1/audit").json()
    assert first["chain_intact"] is True
    assert second["chain_intact"] is True
    assert second["chain_length"] >= first["chain_length"]
    assert reads[0] is None  # the first view checks everything
    assert reads[1] is not None  # the next one only what was added since
    assert len(second["events"]) <= 100


def test_the_status_counts_releases_and_refusals_for_the_operators_tenant(
    server: ConsoleServer, identities: dict[str, Any], migrator: Engine
) -> None:
    """Stabilization R33: the overview shows recent releases and refusals (blueprint 22),
    counts only, for the operator's own tenant."""
    operator = Browser(server, identities, "operator-a")
    body = operator.http.get("/api/v1/status").json()
    assert isinstance(body["releases_last_24h"], int)
    with migrator.connect() as db:
        denied = db.execute(text(
            "SELECT count(*) FROM pel.audit_events WHERE at > now() - interval '24 hours' "
            "AND (body_canonical::jsonb ->> 'tenant_id') = 'tenant-synth-a' "
            "AND (body_canonical::jsonb ->> 'outcome') IN ('denied', 'error')")).scalar_one()  # fmt: skip
    shown = sum(r["count"] for r in body["refusals_last_24h"])
    assert shown <= denied  # top 20 groups at most
    assert denied == 0 or shown > 0
    for row in body["refusals_last_24h"]:
        assert set(row) == {"outcome", "reason", "count"}  # no user, payload or capability text


def test_the_operator_sees_the_registry_and_revokes_a_grant_and_a_device(
    server: ConsoleServer,
    identities: dict[str, Any],
    migrator: Engine,
    live_real: Any,
    tokens: Any,
) -> None:
    """Stabilization R31: revocation from the console takes effect at the gateway's next call."""
    from tests.services.conftest import new_grant

    grant_id = new_grant(migrator, "user-analyst-a")
    operator = Browser(server, identities, "operator-a")
    listing = operator.http.get("/api/v1/registry").json()
    assert any(g["grant_id"] == grant_id and g["live"] for g in listing["grants"])
    assert {p["user_id"] for p in listing["people"]} >= {"user-analyst-a", "user-operator-a"}
    assert all(set(d) == {"client_id", "kind", "enrolled", "recipient_profile", "revoked_at",
                          "yours"} for d in listing["devices"])  # fmt: skip

    analyst = tokens.password("pel-test-runner", "analyst-a")
    count = {"resource": "finance_db", "operation": "count",
             "parameters": {"field": "salary_usd", "department": "engineering"}}  # fmt: skip
    assert live_real.call(analyst, "compute_privately", count).get("isError") is not True
    assert operator.post(f"/api/v1/grants/{grant_id}/revoke", {}).json()["revoked"] is True
    after = live_real.call(analyst, "compute_privately", count)
    assert after["isError"] is True  # the very next call is refused
    assert operator.post(f"/api/v1/grants/{grant_id}/revoke", {}).status_code == 404  # done
    assert operator.post("/api/v1/grants/grant-of-another-tenant/revoke", {}).status_code == 404
    assert operator.post(f"/api/v1/grants/{grant_id}/revoke", {}, csrf=False).status_code == 403

    # A device: a throwaway client, revoked; the console's own client cannot be.
    client = f"pel-device-r31-{secrets.token_hex(3)}"
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.clients (client_id, tenant_id, kind, device_id, enrolled, "
            "recipient_profile) VALUES (:c, 'tenant-synth-a', 'device', :c, true, 'external_safe')"
        ), {"c": client})  # fmt: skip
    assert operator.post(f"/api/v1/devices/{client}/revoke", {}).json()["revoked"] is True
    with migrator.connect() as db:
        assert db.execute(text("SELECT revoked_at IS NOT NULL FROM pel.clients WHERE client_id = :c"),
                          {"c": client}).scalar_one()  # fmt: skip
    own = operator.http.get("/api/v1/session").json()
    yours = next(d["client_id"] for d in operator.http.get("/api/v1/registry").json()["devices"]
                 if d["yours"])  # fmt: skip
    assert own["user_id"] == "user-operator-a"
    assert operator.post(f"/api/v1/devices/{yours}/revoke", {}).status_code == 409
    new_grant(migrator, "user-analyst-a")  # leave the analyst a live grant for later tests


def test_people_with_data_roles_cannot_see_or_revoke_the_registry(
    server: ConsoleServer, identities: dict[str, Any]
) -> None:
    analyst = Browser(server, identities, "analyst-a")
    assert analyst.http.get("/api/v1/registry").status_code == 403
    assert analyst.post("/api/v1/grants/any/revoke", {}).status_code == 403


def test_the_console_role_cannot_undo_a_revocation(
    real_settings: Settings, migrator: Engine
) -> None:
    """Remediation S4: the console may set ``revoked_at`` but never clear or move it; reinstating
    is the owner's (``pel_migrator``, through ``pelctl``), so the console cannot re-issue."""
    from tests.services.conftest import new_grant

    grant = new_grant(migrator, "user-analyst-b")
    engine = make_engine(real_settings, "console", pool_size=1)
    try:
        with engine.begin() as db:  # revoking is still the console's to do
            db.execute(text("UPDATE pel.grants SET revoked_at = now() WHERE id = :g"), {"g": grant})
        for statement in (
            "UPDATE pel.grants SET revoked_at = NULL WHERE id = :g",
            "UPDATE pel.grants SET revoked_at = now() + interval '1 year' WHERE id = :g",
        ):
            with pytest.raises(Exception, match="revocation is final"), engine.begin() as db:
                db.execute(text(statement), {"g": grant})
        with migrator.begin() as db:  # a revoked device, as the console would leave it
            db.execute(text("UPDATE pel.clients SET revoked_at = now() "
                            "WHERE client_id = 'pel-unenrolled'"))  # fmt: skip
        with pytest.raises(Exception, match="revocation is final"), engine.begin() as db:
            db.execute(text("UPDATE pel.clients SET revoked_at = NULL "
                            "WHERE client_id = 'pel-unenrolled'"))  # fmt: skip
    finally:
        engine.dispose()
        with migrator.begin() as db:  # the owner's role may reinstate
            db.execute(text("UPDATE pel.clients SET revoked_at = NULL "
                            "WHERE client_id = 'pel-unenrolled'"))  # fmt: skip
    with migrator.connect() as db:
        assert db.execute(text("SELECT revoked_at FROM pel.grants WHERE id = :g"),
                          {"g": grant}).scalar_one() is not None  # fmt: skip
    new_grant(migrator, "user-analyst-b")  # leave analyst B a live grant, as other tests expect
