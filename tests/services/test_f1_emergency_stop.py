"""F1 emergency stop against real PostgreSQL and a running gateway (ADR-0033, migration 0025).

Setting the stop cancels running and queued work, nothing new starts (the claim reads the flag in
its own query), the gateway answers only a few read-only tools, and only the owner's role lifts
it. Every test lifts it again, whatever happens, so no other test runs under a stop.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from pel_core import emergency
from pel_core.clock import utc_now
from pel_core.db.engine import make_engine
from pel_core.jobs.states import JobState
from pel_core.jobs.store import PostgresJobStore
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens
from tests.services.test_p3_artifacts import who
from tests.services.test_p8_console import server  # noqa: F401 (fixture)

pytestmark = pytest.mark.services
COUNT = {"operation": "count", "resource": "finance_db",
         "parameters": {"field": "salary_usd", "department": "engineering"}}  # fmt: skip


@pytest.fixture(autouse=True)
def _always_lifted(migrator: Engine) -> Iterator[None]:
    emergency.lift(migrator, "test")
    yield
    emergency.lift(migrator, "test")
    with migrator.begin() as db:  # a stop request this test left unprocessed must not linger
        db.execute(text("UPDATE pel.operator_commands SET status = 'expired', "
                        "outcome = 'not_picked_up', finished_at = now() "
                        "WHERE action = 'emergency_stop' AND status = 'pending'"))  # fmt: skip


def wait_for(check: Any, seconds: float = 15.0) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.1)
    raise AssertionError("timed out")


def state(engine: Engine, job_id: str) -> str:
    with engine.connect() as db:
        return str(db.execute(text("SELECT state FROM pel.jobs WHERE id = :j"),
                              {"j": job_id}).scalar_one())  # fmt: skip


def test_the_stop_cancels_work_refuses_tools_and_only_the_owner_lifts_it(
    live_real: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine,
    real_settings: Settings,
) -> None:  # fmt: skip
    token = tokens.password("pel-test-runner", "analyst-a")
    running = live_real.call(token, "submit_mock_task", {"duration_ms": 30_000, "value": 7})
    job_id = running["structuredContent"]["job_id"]
    wait_for(lambda: state(app_engine, job_id) == "running")

    command = emergency.request_stop(migrator, "owner")
    assert command.startswith("cmd-")
    wait_for(lambda: state(app_engine, job_id) == "canceled")
    with migrator.connect() as db:
        done = db.execute(text("SELECT status, outcome, counts FROM pel.operator_commands "
                               "WHERE id = :id"), {"id": command}).one()  # fmt: skip
    assert (done.status, done.outcome) == ("done", "stopped")
    assert done.counts["jobs_stopping"] >= 1

    # Only a few read-only answers while it holds.
    refused = live_real.call(token, "compute_privately", COUNT)
    assert refused.get("isError") is True
    assert live_real.call(token, "submit_mock_task", {"duration_ms": 10, "value": 1})["isError"]
    status = live_real.call(token, "get_system_status", {})["structuredContent"]
    assert (status["state"], status["emergency_stop"]) == ("stopped", True)
    assert not live_real.call(token, "get_my_permissions", {}).get("isError")

    # The gateway's and the console's roles cannot lift it.
    console = make_engine(real_settings, "console", pool_size=1)
    try:
        for engine in (app_engine, console):
            with pytest.raises(DBAPIError), engine.begin() as db:
                db.execute(text("UPDATE pel.emergency_state SET active = false"))
    finally:
        console.dispose()
    assert emergency.status(migrator).active is True

    assert emergency.lift(migrator, "owner") is True
    lifted = emergency.status(migrator)
    assert (lifted.active, lifted.lifted_by) == (False, "pelctl:owner")
    wait_for(lambda: not live_real.call(token, "compute_privately", COUNT).get("isError"))


def test_nothing_is_claimed_while_the_stop_holds(app_engine: Engine, migrator: Engine) -> None:
    store = PostgresJobStore(app_engine, utc_now)
    owner = who()
    job = store.submit(owner, "mock_long_task", {"duration_ms": 1, "value": 1},
                       side_effect="private_write")  # fmt: skip
    emergency.request_stop(migrator, "owner")
    assert store.claim("worker-test-stop", ["mock_long_task"], timedelta(seconds=30)) is None
    emergency.lift(migrator, "owner")
    claimed = None
    for _ in range(20):  # other queued test jobs may come first; ours is among the claimable
        found = store.claim("worker-test-stop", ["mock_long_task"], timedelta(seconds=30))
        if found is None:
            break
        if found.id == job.id:
            claimed = found
        store.request_cancel(who(user=found.user_id, tenant=found.tenant_id), found.id)
        store.finish(found, "worker-test-stop", JobState.CANCELED)
        if claimed is not None:
            break
    assert claimed is not None


def test_an_operator_requests_the_stop_from_the_console_and_sees_it(
    server: Any,  # noqa: F811
    identities: dict[str, Any],
    migrator: Engine,
) -> None:
    from tests.services.test_p8_console import Browser

    operator = Browser(server, identities, "operator-a")
    response = operator.post("/api/v1/commands/emergency_stop", {})
    assert response.status_code == 202
    assert operator.post("/api/v1/commands/emergency_stop/ollama", {}).status_code == 400
    with migrator.connect() as db:
        pending = db.execute(text("SELECT requested_by FROM pel.operator_commands WHERE id = :id"),
                             {"id": response.json()["command_id"]}).scalar_one()  # fmt: skip
    assert pending == "user-operator-a"
    # The console only records it; the flag is set by the gateway carrying it out (or pelctl).
    assert operator.http.get("/api/v1/status").json()["emergency_stop"]["active"] is False
    emergency.request_stop(migrator, "owner")
    assert operator.http.get("/api/v1/status").json()["emergency_stop"]["active"] is True
    analyst = Browser(server, identities, "analyst-a")
    assert analyst.post("/api/v1/commands/emergency_stop", {}).status_code == 403
