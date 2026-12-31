"""Remediation of 2026-12-31, security findings, against Keycloak, PostgreSQL and a running
gateway. Each test fails on the code at bd6dcab.

S1 repeating a call with the same key after its grant ended used to return the stored result;
S6 an emergency stop used to wait behind housekeeping, skip jobs another transaction held, and
   expire unrun after five minutes;
S7 a gateway without local models never cleaned what a crashed one left.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core import emergency
from pel_core.cli import revoke_grant
from pel_core.clock import utc_now
from pel_core.gateway.app import build_real_gateway
from pel_core.jobs.store import PostgresJobStore
from pel_core.settings import Settings
from pel_core.system.commands import CommandRunner
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_f1_emergency_stop import state, wait_for
from tests.services.test_p3_artifacts import who
from tests.services.test_p45_ask import FakePlanner, aggregate, live_ask, planner

pytestmark = pytest.mark.services
__all__ = ["live_ask", "planner"]
QUESTION = "What is the average salary in engineering?"


@pytest.fixture(autouse=True)
def _as_before(migrator: Engine) -> Iterator[None]:
    emergency.lift(migrator, "test")
    yield
    emergency.lift(migrator, "test")
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.operator_commands SET status = 'expired', "
                        "outcome = 'not_picked_up', finished_at = now() "
                        "WHERE action = 'emergency_stop' AND status = 'pending'"))  # fmt: skip
    new_grant(migrator, "user-analyst-a")


# --- S1 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("ending", ["revoked", "replaced", "expired"])
def test_repeating_a_call_does_not_return_a_result_whose_grant_ended(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine, ending: str
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    arguments = {"request": QUESTION, "wait_seconds": 20,
                 "idempotency_key": f"again-{secrets.token_hex(6)}"}  # fmt: skip
    first = live_ask.call(tokens.password("pel-test-runner", "analyst-a"), "ask", arguments)
    assert first["structuredContent"]["result"]["releases"], first
    if ending == "revoked":
        revoke_grant(migrator, grant)
    elif ending == "replaced":
        new_grant(migrator, "user-analyst-a")
    else:
        with migrator.begin() as db:
            db.execute(text("UPDATE pel.grants SET expires_at = now() - interval '1 second' "
                            "WHERE id = :g"), {"g": grant})  # fmt: skip
    again = live_ask.call(tokens.password("pel-test-runner", "analyst-a"), "ask", arguments)
    body = again.get("structuredContent") or {}
    assert again.get("isError") is True, again
    assert "result" not in body
    assert "releases" not in str(again)


# --- S6 ----------------------------------------------------------------------------------------


def test_the_stop_reaches_a_job_another_transaction_holds(
    app_engine: Engine, migrator: Engine
) -> None:
    store = PostgresJobStore(app_engine, utc_now)
    job = store.submit(who(), "mock_long_task", {"duration_ms": 1, "value": 1},
                       side_effect="private_write")  # fmt: skip
    emergency.request_stop(migrator, "owner")  # so no worker of another test claims it
    holder = migrator.connect()
    holder.execute(text("SELECT 1 FROM pel.jobs WHERE id = :j FOR UPDATE"), {"j": job.id})
    threading.Timer(1.0, holder.close).start()
    store.cancel_all("emergency_stop")
    assert state(app_engine, job.id) == "canceled"


def test_a_stop_request_is_never_left_to_expire(app_engine: Engine, migrator: Engine) -> None:
    """A stop asked for while the gateway was busy or down is still carried out."""
    command = f"cmd-{secrets.token_hex(16)}"
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.operator_commands (id, action, target, tenant_id, requested_by, "
            "requested_at) VALUES (:id, 'emergency_stop', '', 'machine', 'pelctl:owner', "
            "now() - interval '20 minutes')"), {"id": command})  # fmt: skip
    jobs = PostgresJobStore(app_engine, utc_now)
    CommandRunner(app_engine, utc_now, None, None, jobs, timedelta(days=30),
                  emergency=emergency.EmergencyState(app_engine, utc_now)).run_pending()  # fmt: skip
    with migrator.connect() as db:
        status = db.execute(text("SELECT status FROM pel.operator_commands WHERE id = :i"),
                            {"i": command}).scalar_one()  # fmt: skip
    assert status == "done"
    assert emergency.status(migrator).active is True


def test_lifting_a_stop_also_ends_requests_made_before_it(migrator: Engine) -> None:
    command = emergency.request_stop(migrator, "owner")
    emergency.lift(migrator, "owner")
    with migrator.connect() as db:
        status = db.execute(text("SELECT status FROM pel.operator_commands WHERE id = :i"),
                            {"i": command}).scalar_one()  # fmt: skip
    assert status == "expired"  # it must not stop the Spark again after the owner resumed it


def test_the_stop_does_not_wait_for_housekeeping(
    real_settings: Settings, tokens: Tokens, migrator: Engine, app_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    gateway = build_real_gateway(real_settings)
    busy, let_go = threading.Event(), threading.Event()
    swept_after: list[bool] = []

    def slow(*_: Any, **__: Any) -> int:
        busy.set()
        let_go.wait(60)
        return 0

    assert gateway.artifacts is not None
    monkeypatch.setattr(gateway.jobs, "purge_payloads", slow)
    monkeypatch.setattr(gateway.artifacts, "sweep", lambda: swept_after.append(True))
    live = serve(gateway, real_settings)
    running = next(live)
    try:
        assert busy.wait(10)
        token = tokens.password("pel-test-runner", "analyst-a")
        job = running.call(token, "submit_mock_task", {"duration_ms": 30_000, "value": 7})
        job_id = job["structuredContent"]["job_id"]
        wait_for(lambda: state(app_engine, job_id) == "running")
        started = time.monotonic()
        emergency.request_stop(migrator, "owner")
        wait_for(lambda: state(app_engine, job_id) in {"canceled", "failed"}, seconds=10)
        assert time.monotonic() - started < 8
    finally:
        threading.Timer(1.0, let_go.set).start()
        live.close()
        monkeypatch.undo()
    assert swept_after == []  # a closing gateway starts no further housekeeping


# --- S7 ----------------------------------------------------------------------------------------


def test_a_gateway_without_models_also_removes_what_a_crash_left(real_settings: Settings) -> None:
    work = Path.home() / ".local/share/mcp-pel/work"
    left = [work / folder / f"job-{secrets.token_hex(4)}"
            for folder in ("video", "speech", "private-api", "extract")]  # fmt: skip
    for folder in left:
        folder.mkdir(parents=True)
        (folder / "in.mp4").write_bytes(b"private")
    assert not real_settings.enable_local_inference
    gateway = build_real_gateway(real_settings)
    try:
        assert [f.name for f in left if f.exists()] == []
    finally:
        gateway.close()
        import shutil

        for folder in left:
            shutil.rmtree(folder, ignore_errors=True)


def test_a_gateway_never_cleans_up_beside_another_one(real_settings: Settings) -> None:
    first = build_real_gateway(real_settings)
    folder = Path.home() / ".local/share/mcp-pel/work/extract" / f"job-{secrets.token_hex(4)}"
    folder.mkdir(parents=True)  # the first gateway's running step
    try:
        second = build_real_gateway(real_settings)
        second.close()
        assert folder.exists()
    finally:
        folder.rmdir()
        first.close()
