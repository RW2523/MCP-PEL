"""P2 tests against the real local PostgreSQL and Keycloak. Synthetic identities and data only.

Run with ``make test-services`` after ``make stack-up``, ``pelctl load-synthetic`` and
``pelctl seed-dev-registry``.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, exc, text

from pel_core.audit import verify_chain
from pel_core.audit.postgres import PostgresAuditLog, read_chain
from pel_core.cli import revoke_grant
from pel_core.clock import utc_now
from pel_core.errors import PelError
from pel_core.gateway.service import GatewayService
from pel_core.guard import ReleaseGuard
from pel_core.identity.jwks import IssuerKeys
from pel_core.identity.registry import RegistryIdentityResolver
from pel_core.identity.tokens import JwtVerifier
from pel_core.ledger import PostgresReleaseCommitter
from pel_core.policy import CedarPolicyEngine, PolicyDocument, PolicySet, load_policy_set
from pel_core.receipts import SignedReceipt, load_public_key, verify_receipt
from pel_core.registry import CapabilityRegistry
from pel_core.registry.builtin import BUILTIN_CAPABILITIES
from pel_core.runtime.postgres_finance import PostgresFinanceStore
from pel_core.schemas import ErrorCode, ReasonCode, TrustedContext
from pel_core.settings import Settings
from pel_core.synthetic import TENANT_A, TENANT_B, generate
from tests.conftest import POLICY_DIR, find_leaks
from tests.services.conftest import LiveReal, Tokens, new_grant

pytestmark = pytest.mark.services
REPO = Path(__file__).resolve().parents[2]


def args(operation: str = "calculate_average", department: str = "engineering") -> dict[str, Any]:
    return {
        "operation": operation,
        "resource": "finance_db",
        "parameters": {"field": "salary_usd", "department": department},
    }


def expected_average(tenant: str, department: str) -> int:
    values = [e.salary_usd for e in generate().cohort(tenant, department)]
    return round(sum(values) / len(values))


@pytest.fixture(scope="module")
def keys(real_settings: Settings) -> IssuerKeys:
    # Keys over loopback (issuer_keys_url), as the gateway fetches them; the issuer name may be
    # the Tailscale one, which need not resolve on the Spark itself.
    issuer_keys = IssuerKeys(
        str(real_settings.issuer_keys_url or real_settings.issuer_url).rstrip("/")
    )
    issuer_keys.refresh()
    return issuer_keys


@pytest.fixture
def resolve(
    real_settings: Settings, app_engine: Engine, keys: IssuerKeys
) -> Callable[[str], TrustedContext | None]:
    verifier = JwtVerifier(
        issuer=str(real_settings.issuer_url).rstrip("/"),
        audience=real_settings.resource_url,
        keys=keys,
        clock=utc_now,
    )
    resolver = RegistryIdentityResolver(app_engine, utc_now, lambda: "pv-test")

    def run(token: str) -> TrustedContext | None:
        verified = verifier.verify(token)
        return None if verified is None else resolver.resolve_verified(verified)

    return run


# ------------------------------------------------------------------ database privileges


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM finance.employees LIMIT 1",
        "SELECT * FROM finance.salary_cohort('tenant-synth-a', 'engineering')",
        "UPDATE pel.audit_events SET body_canonical = 'x'",
        "DELETE FROM pel.audit_events",
        "DELETE FROM pel.disclosure_events",
        "UPDATE pel.release_receipts SET signature = 'x'",
        "UPDATE pel.grants SET revoked_at = NULL",
        "INSERT INTO pel.user_roles (user_id, role) VALUES ('user-employee-a', 'financial_analyst')",
        "INSERT INTO pel.grants (id, user_id, purpose, issued_at, expires_at, approved_by) "
        "VALUES ('g', 'user-employee-a', 'x', now(), now() + interval '1 hour', 'me')",
        "CREATE TABLE pel.evil (x int)",
        "SET ROLE pel_owner",
    ],
)
def test_the_gateway_role_cannot_read_data_or_change_the_registry(
    app_engine: Engine, statement: str
) -> None:
    with pytest.raises(exc.ProgrammingError), app_engine.begin() as db:
        db.execute(text(statement))


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM finance.employees LIMIT 1",
        "SELECT * FROM pel.users",
        "SELECT * FROM pel.disclosure_events",
        "CREATE FUNCTION finance.leak() RETURNS SETOF finance.employees AS 'SELECT * FROM finance.employees' LANGUAGE sql",
    ],
)
def test_the_query_role_can_only_execute_the_aggregate(
    query_engine: Engine, statement: str
) -> None:
    with pytest.raises(exc.ProgrammingError), query_engine.begin() as db:
        db.execute(text(statement))


def test_the_aggregate_function_returns_only_count_sum_and_opaque_keys(
    query_engine: Engine,
) -> None:
    with query_engine.connect() as db:
        row = (
            db.execute(
                text("SELECT * FROM finance.salary_cohort(:t, :d)"),
                {"t": TENANT_A, "d": "engineering"},
            )
            .mappings()
            .one()
        )
    assert set(row) == {"cohort_size", "total", "members"}
    assert row["cohort_size"] == 14
    assert all(len(key) == 32 and "PELCANARY" not in key for key in row["members"])
    assert find_leaks(json.dumps(dict(row), default=list), generate()) == []


def test_migrations_are_at_head(real_settings: Settings) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "current"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    heads = sorted(Path(REPO, "src/pel_core/db/migrations/versions").glob("0*.py"))
    assert f"{heads[-1].name[:4]} (head)" in result.stdout


# ------------------------------------------------------------------ identity matrix


def test_a_real_analyst_token_resolves_from_the_registry(
    tokens: Tokens, resolve: Callable[[str], TrustedContext | None], migrator: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    ctx = resolve(tokens.password("pel-test-runner", "analyst-a"))
    assert ctx is not None
    assert (ctx.user_id, ctx.tenant_id, ctx.roles) == (
        "user-analyst-a",
        TENANT_A,
        frozenset({"financial_analyst"}),
    )
    assert (ctx.device_id, ctx.device_enrolled, ctx.grant_id, ctx.purpose) == (
        "device-test-runner",
        True,
        grant,
        "financial_reporting",
    )
    assert ctx.expires_at - ctx.issued_at <= timedelta(minutes=5)


def test_every_real_token_resolves_whatever_its_session_id(
    tokens: Tokens, resolve: Callable[[str], TrustedContext | None]
) -> None:
    """Keycloak session ids are base64url; about one in ten starts with '-' or '_'. Each of those
    once failed identifier validation and turned a valid sign-in into a 401 (found 2026-12-20)."""
    for _ in range(40):
        assert resolve(tokens.password("pel-test-runner", "analyst-a")) is not None


def test_identity_matrix(
    tokens: Tokens, resolve: Callable[[str], TrustedContext | None], migrator: Engine
) -> None:
    good = tokens.password("pel-test-runner", "analyst-a")
    head, body, signature = good.split(".")
    cases: dict[str, str] = {
        "wrong audience": tokens.password("pel-no-audience", "analyst-a"),
        "wrong issuer": tokens.password("pel-test-runner", "analyst-a", other_realm=True),
        "tampered signature": f"{head}.{body}.{signature[:-4]}AAAA",
        "spoofed payload": f"{head}.{body[:-6]}AAAAAA.{signature}",
        "client of another tenant": tokens.password("pel-test-runner-b", "analyst-a"),
    }
    for label, token in cases.items():
        assert resolve(token) is None, label


def test_unregistered_client_and_disabled_user_are_refused(
    tokens: Tokens, resolve: Callable[[str], TrustedContext | None], migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    with migrator.begin() as db:
        db.execute(
            text("UPDATE pel.clients SET revoked_at = now() WHERE client_id = 'pel-test-runner'")
        )
    try:
        assert resolve(token) is None
    finally:
        with migrator.begin() as db:
            db.execute(
                text("UPDATE pel.clients SET revoked_at = NULL WHERE client_id = 'pel-test-runner'")
            )
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.users SET active = false WHERE id = 'user-analyst-a'"))
    try:
        assert resolve(token) is None
    finally:
        with migrator.begin() as db:
            db.execute(text("UPDATE pel.users SET active = true WHERE id = 'user-analyst-a'"))
    assert resolve(token) is not None


def test_a_person_through_an_agent_client_is_refused(
    tokens: Tokens, resolve: Callable[[str], TrustedContext | None], migrator: Engine
) -> None:
    """Keycloak cannot issue this token, so misconfigure the registry instead: the check must hold."""
    token = tokens.password("pel-test-runner", "analyst-a")
    with migrator.begin() as db:
        db.execute(
            text("UPDATE pel.clients SET kind = 'agent' WHERE client_id = 'pel-test-runner'")
        )
    try:
        assert resolve(token) is None
    finally:
        with migrator.begin() as db:
            db.execute(
                text("UPDATE pel.clients SET kind = 'device' WHERE client_id = 'pel-test-runner'")
            )
    assert resolve(token) is not None


def test_unenrolled_device_and_revoked_grant(
    tokens: Tokens, resolve: Callable[[str], TrustedContext | None], migrator: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    unenrolled = resolve(tokens.password("pel-unenrolled", "analyst-a"))
    assert unenrolled is not None
    assert unenrolled.device_enrolled is False
    assert revoke_grant(migrator, grant)
    revoked = resolve(tokens.password("pel-test-runner", "analyst-a"))
    assert revoked is not None
    assert (revoked.grant_id, revoked.purpose) == (None, None)


def test_expired_token_is_refused(
    tokens: Tokens, real_settings: Settings, app_engine: Engine, keys: IssuerKeys
) -> None:
    later = utc_now() + timedelta(minutes=6)
    verifier = JwtVerifier(
        issuer=str(real_settings.issuer_url).rstrip("/"),
        audience=real_settings.resource_url,
        keys=keys,
        clock=lambda: later,
    )
    assert verifier.verify(tokens.password("pel-test-runner", "analyst-a")) is None


def test_agent_token_carries_delegation_from_the_registry(
    tokens: Tokens, resolve: Callable[[str], TrustedContext | None]
) -> None:
    ctx = resolve(tokens.agent())
    assert ctx is not None
    assert (ctx.user_id, ctx.agent_id, ctx.delegation_parent) == (
        "svc-agent-ext-1",
        "agent-ext-1",
        "user-employee-a",
    )
    assert ctx.roles == frozenset({"external_agent"})
    assert ctx.sponsor_roles == frozenset({"employee"})


# ------------------------------------------------------------------ end to end over HTTP


def test_real_mode_end_to_end(
    live_real: LiveReal, tokens: Tokens, migrator: Engine, real_settings: Settings
) -> None:
    new_grant(migrator, "user-analyst-a")
    new_grant(migrator, "user-analyst-b")
    analyst = tokens.password("pel-test-runner", "analyst-a")

    listing = live_real.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, analyst).json()
    assert [t["name"] for t in listing["result"]["tools"]] == [
        "list_capabilities",
        "compute_privately",
        "compare_privately",
        "submit_mock_task",
        "get_job_status",
        "cancel_job",
        "get_job_result",
        "store_artifact",
        "list_artifacts",
        "delete_artifact",
        "extract_presentation",  # E5a (ADR-0025): needs only the artifact store and the sandbox
        "analyze_document",  # F1 (ADR-0033): confined readers
        "process_video",  # ADR-0051: needs ffmpeg, which DGX OS has
        "estimate_job_resources",  # E7 (ADR-0026): offered whenever a job tool is
        # F1 (ADR-0033): answers about the caller, a preview, and access requests
        "get_my_permissions",
        "get_disclosure_status",
        "verify_receipt",
        "list_models",
        "get_model_status",
        "get_system_status",
        "list_my_jobs",  # W4 (ADR-0039): the caller's own history and approvals
        "list_my_approvals",
        "preview_execution",
        "request_access",
        "get_access_status",
    ]

    result = live_real.call(analyst, "compute_privately", args())
    content = result["structuredContent"]
    assert result["isError"] is False
    assert content["result"]["value"] == expected_average(TENANT_A, "engineering")
    receipt_id = content["release"]["receipt_id"]

    with migrator.connect() as db:
        row = db.execute(
            text(
                "SELECT receipt_id, key_id, body_canonical, signature FROM pel.release_receipts "
                "WHERE receipt_id = :r"
            ),
            {"r": receipt_id},
        ).one()
    public = load_public_key(real_settings.receipt_key_file.with_suffix(".pub.pem"))
    receipt = SignedReceipt(*row)
    check = verify_receipt(receipt, {receipt.key_id: public}, envelope=content)
    assert check.ok, check.problem
    assert check.body is not None
    assert (check.body["user_id"], check.body["client_id"], check.body["adapter"]) == (
        "user-analyst-a",
        "pel-test-runner",
        "postgres-finance-0.1.0",
    )

    other_tenant = tokens.password("pel-test-runner-b", "analyst-b")
    assert live_real.call(other_tenant, "compute_privately", args())["structuredContent"]["result"][
        "value"
    ] == (expected_average(TENANT_B, "engineering"))
    assert (
        live_real.call(other_tenant, "compute_privately", args(department="sales"))[
            "structuredContent"
        ]["code"]
        == "RELEASE_DENIED"
    )

    denials = {
        "employee": (tokens.password("pel-test-runner", "employee-a"), "POLICY_DENIED"),
        "hr admin": (tokens.password("pel-test-runner", "hr-admin-a"), "POLICY_DENIED"),
        "agent": (tokens.agent(), "POLICY_DENIED"),
        "unenrolled device": (tokens.password("pel-unenrolled", "analyst-a"), "POLICY_DENIED"),
    }
    for label, (token, code) in denials.items():
        assert (
            live_real.call(token, "compute_privately", args())["structuredContent"]["code"] == code
        ), label
    assert (
        live_real.call(analyst, "compute_privately", args(department="legal"))["structuredContent"][
            "code"
        ]
        == "RELEASE_DENIED"
    )
    assert (
        live_real.call(analyst, "compute_privately", {**args(), "role": "admin"})[
            "structuredContent"
        ]["code"]
        == "INVALID_SCHEMA"
    )

    refused_tokens: tuple[str | None, ...] = (
        None,
        "garbage",
        tokens.password("pel-no-audience", "analyst-a"),
        tokens.password("pel-test-runner", "analyst-a", other_realm=True),
    )
    for refused_token in refused_tokens:
        refused = live_real.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, refused_token)
        assert refused.status_code == 401
        assert "resource_metadata=" in refused.headers["www-authenticate"]

    with httpx2.Client() as http:
        metadata = http.get("http://127.0.0.1:8765/.well-known/oauth-protected-resource/mcp").json()
    assert metadata["resource"].rstrip("/") == real_settings.resource_url
    assert [s.rstrip("/") for s in metadata["authorization_servers"]] == [
        str(real_settings.issuer_url).rstrip("/")
    ]

    chain = verify_chain(read_chain(live_real.gateway.app_engine))
    assert chain.ok
    assert chain.rows >= 10


def _service(
    app_engine: Engine, query_engine: Engine, policies: PolicySet, signer: Any, store: Any = None
) -> GatewayService:
    return GatewayService(
        registry=CapabilityRegistry(BUILTIN_CAPABILITIES),
        policy=CedarPolicyEngine(policies, clock=utc_now),
        store=store or PostgresFinanceStore(query_engine),
        release_guard=ReleaseGuard(utc_now),
        committer=PostgresReleaseCommitter(app_engine, signer, utc_now),
        audit=PostgresAuditLog(app_engine),
        clock=utc_now,
        policy_hash=policies.hash,
    )


def _budget_one() -> PolicySet:
    base = load_policy_set(POLICY_DIR)
    fields = base.by_id("financial_reporting_v1").model_dump()
    fields["disclosure"] = {**fields["disclosure"], "max_releases_per_grant": 1}
    return PolicySet((PolicyDocument.model_validate(fields, strict=False),))


def test_parallel_releases_against_a_budget_of_one(
    tokens: Tokens,
    resolve: Callable[[str], TrustedContext | None],
    migrator: Engine,
    app_engine: Engine,
    query_engine: Engine,
) -> None:
    from pel_core.receipts import ReceiptSigner

    new_grant(migrator, "user-analyst-a")
    ctx = resolve(tokens.password("pel-test-runner", "analyst-a"))
    assert ctx is not None
    service = _service(app_engine, query_engine, _budget_one(), ReceiptSigner.ephemeral())
    outcomes: list[str] = []

    def attempt() -> None:
        try:
            service.call(ctx, "compute_privately", args())
            outcomes.append("released")
        except PelError as error:
            outcomes.append(error.reason.value)

    threads = [threading.Thread(target=attempt) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert outcomes.count("released") == 1, outcomes
    assert outcomes.count("budget_exhausted") == 11
    fresh_session = resolve(tokens.password("pel-test-runner", "analyst-a"))
    with pytest.raises(PelError) as caught:
        service.call(fresh_session, "compute_privately", args())
    assert caught.value.reason is ReasonCode.BUDGET_EXHAUSTED


def test_same_cohort_minus_one_person_is_refused(
    tokens: Tokens,
    resolve: Callable[[str], TrustedContext | None],
    migrator: Engine,
    app_engine: Engine,
    query_engine: Engine,
) -> None:
    from pel_core.receipts import ReceiptSigner

    new_grant(migrator, "user-analyst-a")
    ctx = resolve(tokens.password("pel-test-runner", "analyst-a"))
    service = _service(
        app_engine, query_engine, load_policy_set(POLICY_DIR), ReceiptSigner.ephemeral()
    )
    service.call(ctx, "compute_privately", args("calculate_total"))
    with migrator.begin() as db:
        removed = (
            db.execute(
                text(
                    "DELETE FROM finance.employees WHERE row_key = (SELECT min(row_key) FROM finance.employees "
                    "WHERE tenant_id = :t AND department = 'engineering') RETURNING *"
                ),
                {"t": TENANT_A},
            )
            .mappings()
            .one()
        )
    try:
        with pytest.raises(PelError) as caught:
            service.call(ctx, "compute_privately", args("calculate_total"))
        assert (caught.value.code, caught.value.reason) == (
            ErrorCode.RELEASE_DENIED,
            ReasonCode.DIFFERENCING_RISK,
        )
    finally:
        with migrator.begin() as db:
            db.execute(
                text(
                    "INSERT INTO finance.employees VALUES (:row_key, :tenant_id, :employee_id, :full_name, "
                    ":department, :salary_usd, :hire_year)"
                ),
                dict(removed),
            )
    assert service.call(ctx, "compute_privately", args("calculate_total"))["status"] == "succeeded"


def test_revocation_during_the_computation_blocks_the_release(
    tokens: Tokens,
    resolve: Callable[[str], TrustedContext | None],
    migrator: Engine,
    app_engine: Engine,
    query_engine: Engine,
) -> None:
    from pel_core.receipts import ReceiptSigner

    grant = new_grant(migrator, "user-analyst-a")
    ctx = resolve(tokens.password("pel-test-runner", "analyst-a"))
    inner = PostgresFinanceStore(query_engine)

    class RevokingStore:
        adapter_id = inner.adapter_id

        def aggregate(self, **kwargs: Any) -> Any:
            result = inner.aggregate(**kwargs)
            assert revoke_grant(migrator, grant)
            return result

    service = _service(
        app_engine,
        query_engine,
        load_policy_set(POLICY_DIR),
        ReceiptSigner.ephemeral(),
        RevokingStore(),
    )
    with migrator.connect() as db:
        before = db.execute(
            text("SELECT count(*) FROM pel.disclosure_events WHERE grant_id = :g"), {"g": grant}
        ).scalar_one()
    with pytest.raises(PelError) as caught:
        service.call(ctx, "compute_privately", args())
    assert caught.value.reason is ReasonCode.GRANT_NO_LONGER_VALID
    with migrator.connect() as db:
        after = db.execute(
            text("SELECT count(*) FROM pel.disclosure_events WHERE grant_id = :g"), {"g": grant}
        ).scalar_one()
    assert before == after == 0


def test_an_edited_audit_row_is_detected(migrator: Engine, app_engine: Engine) -> None:
    assert verify_chain(read_chain(app_engine)).ok
    with migrator.connect() as db:
        transaction = db.begin()
        db.execute(
            text(
                "UPDATE pel.audit_events SET body_canonical = replace(body_canonical, 'denied', 'allowed') "
                "WHERE seq = (SELECT min(seq) FROM pel.audit_events WHERE body_canonical LIKE '%denied%')"
            )
        )
        rows = db.execute(
            text("SELECT seq, body_canonical, prev_hash, hash FROM pel.audit_events ORDER BY seq")
        ).all()
        from pel_core.audit import ChainRow

        broken = verify_chain(
            ChainRow(seq=r[0], body_canonical=r[1], prev_hash=r[2], hash=r[3]) for r in rows
        )
        transaction.rollback()
    assert not broken.ok
    assert verify_chain(read_chain(app_engine)).ok


def test_logs_and_audit_hold_no_records_or_tokens(
    live_real: LiveReal, tokens: Tokens, migrator: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    new_grant(migrator, "user-analyst-a")
    analyst = tokens.password("pel-test-runner", "analyst-a")
    with caplog.at_level(logging.DEBUG):
        for department in ("engineering", "sales", "finance", "legal", "x' OR 1=1"):
            live_real.call(analyst, "compute_privately", args(department=department))
        live_real.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, "invalid-token-value")
    assert find_leaks(caplog.text, generate()) == []
    assert analyst not in caplog.text
    assert "invalid-token-value" not in caplog.text
    with migrator.connect() as db:
        audit = "\n".join(db.execute(text("SELECT body_canonical FROM pel.audit_events")).scalars())
    assert find_leaks(audit, generate()) == []
    assert analyst[:40] not in audit


# ------------------------------------------------------------------ the real-mode process


def test_real_mode_process_starts_serves_and_stops(
    real_settings: Settings, tokens: Tokens, migrator: Engine, tmp_path: Path
) -> None:
    new_grant(migrator, "user-analyst-a")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PEL_")}
    env["PEL_POLICY_DIR"] = str(POLICY_DIR)
    log = (tmp_path / "gateway.log").open("w")
    process = subprocess.Popen(
        [sys.executable, "-m", "pel_core.gateway"],
        env=env,
        cwd=tmp_path,
        stdout=log,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while True:
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", real_settings.port)) == 0:
                    break
            assert process.poll() is None, (tmp_path / "gateway.log").read_text()
            assert time.monotonic() < deadline
            time.sleep(0.1)
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "compute_privately", "arguments": args("count")},
        }
        with httpx2.Client(timeout=30) as http:
            reply = http.post(
                f"http://127.0.0.1:{real_settings.port}/mcp",  # loopback, where it is bound
                json=body,
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {tokens.password('pel-test-runner', 'analyst-a')}",
                },
            ).json()
        assert reply["result"]["structuredContent"]["result"]["value"] == 14
    finally:
        process.send_signal(signal.SIGINT)
        process.wait(timeout=20)
        log.close()
    text_log = (tmp_path / "gateway.log").read_text()
    assert process.returncode == 0
    assert "real mode" in text_log
    assert "pv-" in text_log
    assert find_leaks(text_log, generate()) == []


@pytest.mark.parametrize("change", ["grant_bound_to_another_device", "tenant_deactivated"])
def test_registry_changes_during_the_computation_block_the_release(
    change: str,
    tokens: Tokens,
    resolve: Any,
    migrator: Engine,
    app_engine: Engine,
    query_engine: Engine,
) -> None:
    """Audit fix: the release re-check covers the grant's device binding and the tenant."""
    from pel_core.receipts import ReceiptSigner

    grant = new_grant(migrator, "user-analyst-a")
    ctx = resolve(tokens.password("pel-test-runner", "analyst-a"))
    inner = PostgresFinanceStore(query_engine)
    statements = {
        "grant_bound_to_another_device": (
            "UPDATE pel.grants SET client_id = 'pel-unenrolled' WHERE id = :g",
            "UPDATE pel.grants SET client_id = NULL WHERE id = :g",
        ),
        "tenant_deactivated": (
            "UPDATE pel.tenants SET active = false WHERE id = 'tenant-synth-a'",
            "UPDATE pel.tenants SET active = true WHERE id = 'tenant-synth-a'",
        ),
    }
    apply, restore = statements[change]

    class ChangingStore:
        adapter_id = inner.adapter_id

        def aggregate(self, **kwargs: Any) -> Any:
            result = inner.aggregate(**kwargs)
            with migrator.begin() as db:
                db.execute(text(apply), {"g": grant})
            return result

    service = _service(
        app_engine,
        query_engine,
        load_policy_set(POLICY_DIR),
        ReceiptSigner.ephemeral(),
        ChangingStore(),
    )
    try:
        with pytest.raises(PelError) as caught:
            service.call(ctx, "compute_privately", args())
        assert caught.value.reason is ReasonCode.GRANT_NO_LONGER_VALID
        with migrator.connect() as db:
            released = db.execute(
                text("SELECT count(*) FROM pel.disclosure_events WHERE grant_id = :g"),
                {"g": grant},
            ).scalar_one()
        assert released == 0
    finally:
        with migrator.begin() as db:
            db.execute(text(restore), {"g": grant})
        new_grant(migrator, "user-analyst-a")
