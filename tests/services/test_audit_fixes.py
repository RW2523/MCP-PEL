"""Regression tests for the end-to-end code audit (2026-12-21), against real PostgreSQL and
Keycloak. Each test names the defect it guards against."""

from __future__ import annotations

import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import BigInteger, Engine, Integer, text

from pel_core.adapters import LifecycleManager
from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.mock import MANIFEST as MOCK_MANIFEST
from pel_core.adapters.mock import MockAdapter
from pel_core.cli import revoke_grant
from pel_core.db.tables import metadata
from pel_core.gateway.app import StartupError, build_real_gateway
from pel_core.jobs import PostgresJobStore
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.settings import Settings
from pel_core.synthetic import TENANT_A
from tests.services.conftest import LiveReal, Tokens, new_grant

pytestmark = pytest.mark.services


def sized() -> MockAdapter:
    manifest = load_manifest(MOCK_MANIFEST)
    resources = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    return MockAdapter(manifest=manifest.model_copy(update={"resources": resources}))


def status(live: LiveReal, token: str, job_id: str) -> str:
    body = live.call(token, "get_job_status", {"job_id": job_id})["structuredContent"]
    return str(body["state"])


def wait_for(live: LiveReal, token: str, job_id: str, states: set[str], seconds: float) -> str:
    deadline = time.monotonic() + seconds
    while (state := status(live, token, job_id)) not in states:
        assert time.monotonic() < deadline, state
        time.sleep(0.1)
    return state


def error_code(engine: Engine, job_id: str) -> str | None:
    with engine.connect() as db:
        code = db.execute(
            text("SELECT error_code FROM pel.jobs WHERE id = :j"), {"j": job_id}
        ).scalar_one()
    return None if code is None else str(code)


# --- live revocation (CLAUDE.md invariant 2: revocation applies to in-flight work) ---------


@pytest.mark.parametrize("change", ["revoked", "bound_to_another_device"])
def test_a_running_job_stops_when_its_grant_ends(
    change: str, live_real: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    try:
        job_id = live_real.call(token, "submit_mock_task", {"duration_ms": 30000, "value": 5})[
            "structuredContent"
        ]["job_id"]
        wait_for(live_real, token, job_id, {"running"}, 10)
        if change == "revoked":
            assert revoke_grant(migrator, grant)
        else:
            with migrator.begin() as db:
                db.execute(
                    text("UPDATE pel.grants SET client_id = 'pel-unenrolled' WHERE id = :g"),
                    {"g": grant},
                )
        started = time.monotonic()
        assert wait_for(live_real, token, job_id, {"failed", "succeeded", "canceled"}, 20) == (
            "failed"
        )
        assert time.monotonic() - started < 15  # within a few re-checks, not after 30 s
        assert error_code(app_engine, job_id) == "not_authorized"
        result = live_real.call(token, "get_job_result", {"job_id": job_id})
        assert result["isError"] is True
    finally:
        new_grant(migrator, "user-analyst-a")


# --- identity isolation ---------------------------------------------------------------------


def context(agent: str | None = None, user: str = "user-analyst-a") -> TrustedContext:
    now = datetime.now(UTC)
    return TrustedContext(
        user_id=user,
        tenant_id=TENANT_A,
        roles=frozenset({"financial_analyst"}),
        client_id="pel-test-runner",
        device_id="device-test-runner",
        device_enrolled=True,
        session_id="sess-test",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(hours=1),
        policy_version="pv-test",
        agent_id=agent,
    )


def test_idempotency_keys_are_scoped_to_the_acting_agent(app_engine: Engine) -> None:
    store = PostgresJobStore(app_engine, lambda: datetime.now(UTC))
    key = f"k-{secrets.token_hex(8)}"
    arguments = {"duration_ms": 10, "value": 1}
    direct = store.submit(
        context(), "mock_long_task", arguments, side_effect="none", idempotency_key=key
    )
    through_agent = store.submit(
        context("agent-ext-1"),
        "mock_long_task",
        arguments,
        side_effect="none",
        idempotency_key=key,
    )
    assert through_agent.id != direct.id
    assert through_agent.agent_id == "agent-ext-1"
    again = store.submit(
        context("agent-ext-1"),
        "mock_long_task",
        arguments,
        side_effect="none",
        idempotency_key=key,
    )
    assert again.id == through_agent.id
    assert store.get_for_owner(context(), through_agent.id) is None
    assert store.get_for_owner(context("agent-ext-1"), direct.id) is None
    for job in (direct, through_agent):
        store.request_cancel(context(job.agent_id), job.id)


def test_another_tenant_cannot_see_or_touch_a_job(live_real: LiveReal, tokens: Tokens) -> None:
    owner = tokens.password("pel-test-runner", "analyst-a")
    other_tenant = tokens.password("pel-test-runner-b", "analyst-b")
    # A tenant-B person signing in through tenant A's device is refused outright.
    wrong_device = tokens.password("pel-test-runner", "analyst-b")
    refused = live_real.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, wrong_device)
    assert refused.status_code == 401
    job_id = live_real.call(owner, "submit_mock_task", {"duration_ms": 20, "value": 9})[
        "structuredContent"
    ]["job_id"]
    wait_for(live_real, owner, job_id, {"succeeded"}, 10)
    for tool in ("get_job_status", "get_job_result", "cancel_job"):
        reply = live_real.call(other_tenant, tool, {"job_id": job_id})
        assert reply["isError"] is True
        assert reply["structuredContent"]["code"] == "POLICY_DENIED"
    assert status(live_real, owner, job_id) == "succeeded"


# --- discovery fails closed -------------------------------------------------------------------


def test_tools_list_shows_nothing_when_the_identity_lookup_errors(
    live_real: LiveReal, tokens: Tokens, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")

    def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(live_real.gateway.owners, "resolve", broken)
    response = live_real.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token)
    assert response.status_code == 200
    assert response.json()["result"]["tools"] == []


# --- one controller, recovery errors ----------------------------------------------------------


def test_only_one_gateway_controls_applications(real_settings: Settings) -> None:
    first = build_real_gateway(real_settings, adapters={"mock-app": sized()})
    try:
        with pytest.raises(StartupError, match="another gateway"):
            build_real_gateway(real_settings, adapters={"mock-app": sized()})
    finally:
        first.close()
    second = build_real_gateway(real_settings, adapters={"mock-app": sized()})
    second.close()


def test_a_recovery_error_is_a_startup_error_and_releases_control(
    real_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: LifecycleManager) -> list[str]:
        raise RuntimeError("state store unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(LifecycleManager, "recover", broken)
        with pytest.raises(StartupError, match="cannot recover"):
            build_real_gateway(real_settings, adapters={"mock-app": sized()})
    build_real_gateway(real_settings, adapters={"mock-app": sized()}).close()


# --- schema mirror ------------------------------------------------------------------------------


def test_table_mirrors_match_the_database_integer_widths(app_engine: Engine) -> None:
    expected = {"bigint": BigInteger, "integer": Integer}
    with app_engine.connect() as db:
        rows = db.execute(
            text(
                "SELECT table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'pel' AND data_type IN ('bigint', 'integer')"
            )
        ).all()
    columns = {(r.table_name, r.column_name): r.data_type for r in rows}
    checked = 0
    for table in metadata.tables.values():
        for column in table.columns:
            data_type = columns.get((table.name, column.name))
            if data_type is None:
                continue
            assert type(column.type) is expected[data_type], (table.name, column.name)
            checked += 1
    assert checked >= 7
    assert columns[("job_events", "seq")] == columns[("artifacts", "size_bytes")] == "bigint"
