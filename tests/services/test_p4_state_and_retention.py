"""P4.3: lifecycle state in PostgreSQL, recovery after a crashed gateway, and job payload
retention. Real PostgreSQL; the application is the in-memory mock adapter."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.adapters import AppState, LifecycleManager
from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.mock import MANIFEST as MOCK_MANIFEST
from pel_core.adapters.mock import MockAdapter
from pel_core.adapters.state_store import PostgresAppStateStore
from pel_core.clock import utc_now
from pel_core.gateway.app import build_real_gateway
from pel_core.resources import ResourceLedger
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens

pytestmark = pytest.mark.services
APP = "mock-app"


def sized() -> MockAdapter:
    """The mock app, reserving 1 GiB so that recovery has memory to give back."""
    manifest = load_manifest(MOCK_MANIFEST)
    resources = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    return MockAdapter(manifest=manifest.model_copy(update={"resources": resources}))


def running(adapter: MockAdapter) -> bool:
    return bool(adapter.running)


def manager(engine: Engine, adapter: MockAdapter) -> LifecycleManager:
    return LifecycleManager(
        {APP: adapter},
        utc_now,
        ResourceLedger(engine, utc_now),
        PostgresAppStateStore(engine, utc_now),
    )


def stored(engine: Engine) -> Any:
    with engine.connect() as db:
        return db.execute(
            text("SELECT state, controller_id FROM pel.app_instances WHERE app_id = :a"),
            {"a": APP},
        ).one_or_none()


def held(engine: Engine) -> int:
    with engine.connect() as db:
        return int(
            db.execute(
                text(
                    "SELECT count(*) FROM pel.reservations WHERE holder_kind = 'app' "
                    "AND holder_id = :a AND released_at IS NULL"
                ),
                {"a": APP},
            ).scalar_one()
        )


def events(engine: Engine, controller: str) -> list[tuple[str | None, str, str]]:
    with engine.connect() as db:
        rows = db.execute(
            text(
                "SELECT from_state, to_state, reason FROM pel.app_events "
                "WHERE app_id = :a AND controller_id = :c ORDER BY seq"
            ),
            {"a": APP, "c": controller},
        ).all()
    return [(r.from_state, r.to_state, r.reason) for r in rows]


@pytest.fixture
def clean(app_engine: Engine) -> Iterator[None]:
    """Start and end each test with nothing of the mock app running or reserved."""
    manager(app_engine, MockAdapter()).recover()
    yield
    manager(app_engine, MockAdapter()).recover()


def test_every_transition_is_written_through(app_engine: Engine, clean: None) -> None:
    lifecycle = manager(app_engine, MockAdapter())
    lease = lifecycle.ensure_ready(APP, "holder-1")
    assert tuple(stored(app_engine)) == ("ready", lifecycle.controller_id)
    lifecycle.release(lease)
    lifecycle.stop_all()
    assert stored(app_engine).state == "stopped"
    assert [e[1] for e in events(app_engine, lifecycle.controller_id)] == [
        "starting",
        "ready",
        "stopping",
        "stopped",
    ]


def test_a_new_gateway_stops_what_a_crashed_one_left_running(
    app_engine: Engine, clean: None
) -> None:
    adapter = sized()
    crashed = manager(app_engine, adapter)
    crashed.release(crashed.ensure_ready(APP, "holder-1"))
    # The gateway dies here: no stop, no release. Its app is still running, memory still held.
    assert held(app_engine) == 1
    assert running(adapter)

    successor = manager(app_engine, adapter)
    assert successor.recover() == [APP]
    assert not running(adapter)
    assert held(app_engine) == 0
    assert tuple(stored(app_engine)) == ("stopped", successor.controller_id)
    assert events(app_engine, successor.controller_id) == [
        ("ready", "stopped", "recovered_after_restart")
    ]
    assert successor.state(APP) is AppState.STOPPED
    # It starts again normally afterwards.
    successor.release(successor.ensure_ready(APP, "holder-2"))
    assert successor.state(APP) is AppState.READY
    successor.stop_all()


def test_recorded_as_running_but_already_gone_is_still_cleaned_up(
    app_engine: Engine, clean: None
) -> None:
    adapter = sized()
    crashed = manager(app_engine, adapter)
    crashed.release(crashed.ensure_ready(APP, "holder-1"))
    assert held(app_engine) == 1
    adapter.stop()  # the container died with the gateway
    successor = manager(app_engine, adapter)
    assert successor.recover() == [APP]
    assert stored(app_engine).state == "stopped"
    assert held(app_engine) == 0


def test_nothing_to_recover_records_nothing(app_engine: Engine, clean: None) -> None:
    successor = manager(app_engine, MockAdapter())
    assert successor.recover() == []
    assert events(app_engine, successor.controller_id) == []


def test_pel_app_cannot_rewrite_or_delete_lifecycle_history(app_engine: Engine) -> None:
    for statement in (
        "UPDATE pel.app_events SET reason = 'x'",
        "DELETE FROM pel.app_events",
        "DELETE FROM pel.app_instances",
    ):
        with pytest.raises(Exception, match="permission denied"), app_engine.begin() as db:
            db.execute(text(statement))


def wait_state(live: LiveReal, token: str, job_id: str, states: set[str]) -> str:
    deadline = time.monotonic() + 20
    while True:
        state = live.call(token, "get_job_status", {"job_id": job_id})["structuredContent"]["state"]
        if state in states:
            return str(state)
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_finished_job_payloads_are_erased_after_retention(
    live_real: LiveReal, tokens: Tokens, app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    done = live_real.call(token, "submit_mock_task", {"duration_ms": 20, "value": 31337})[
        "structuredContent"
    ]["job_id"]
    running = live_real.call(token, "submit_mock_task", {"duration_ms": 30000, "value": 7})[
        "structuredContent"
    ]["job_id"]
    wait_state(live_real, token, done, {"succeeded"})
    wait_state(live_real, token, running, {"running"})
    assert live_real.call(token, "get_job_result", {"job_id": done})["structuredContent"][
        "result"
    ] == {"value": 31337}

    live_real.gateway.jobs.purge_payloads(timedelta(hours=1))  # older runs' jobs only
    assert live_real.call(token, "get_job_result", {"job_id": done})["structuredContent"][
        "result"
    ] == {"value": 31337}  # too recent to be erased
    assert live_real.gateway.jobs.purge_payloads(timedelta(0)) >= 1

    expired = live_real.call(token, "get_job_result", {"job_id": done})
    assert expired["isError"] is True
    assert expired["structuredContent"]["code"] == "RESULT_EXPIRED"
    with app_engine.connect() as db:  # R26: audited as an unavailable result, not a denial
        reason = db.execute(text(
            "SELECT body_canonical::jsonb ->> 'reason' FROM pel.audit_events "
            "WHERE body_canonical::jsonb ->> 'capability' = 'get_job_result' "
            "ORDER BY seq DESC LIMIT 1")).scalar_one()  # fmt: skip
    assert reason == "result_unavailable"
    assert wait_state(live_real, token, done, {"succeeded"}) == "succeeded"
    with app_engine.connect() as db:
        rows = {
            r.id: r
            for r in db.execute(
                text("SELECT id, request, result, purged_at FROM pel.jobs WHERE id IN (:a, :b)"),
                {"a": done, "b": running},
            )
        }
    assert rows[done].request == {}
    assert rows[done].result is None
    assert rows[done].purged_at is not None
    assert rows[running].request == {"duration_ms": 30000, "value": 7}  # unfinished: kept
    assert rows[running].purged_at is None
    with app_engine.connect() as db:
        again = db.execute(
            text("SELECT purged_at FROM pel.jobs WHERE id = :a"), {"a": done}
        ).scalar_one()
    live_real.gateway.jobs.purge_payloads(timedelta(0))
    with app_engine.connect() as db:
        assert (
            db.execute(
                text("SELECT purged_at FROM pel.jobs WHERE id = :a"), {"a": done}
            ).scalar_one()
            == again
        )  # purged once, not re-stamped
    live_real.call(token, "cancel_job", {"job_id": running})


def test_an_instance_started_outside_mcp_pel_is_stopped_too(
    app_engine: Engine, clean: None
) -> None:
    adapter = sized()
    adapter.start()  # running, but no gateway ever recorded it
    assert stored(app_engine) is None or stored(app_engine).state != "ready"
    successor = manager(app_engine, adapter)
    assert successor.recover() == [APP]
    assert not running(adapter)


def test_building_a_gateway_runs_recovery(
    real_settings: Settings, app_engine: Engine, clean: None
) -> None:
    adapter = sized()
    adapter.start()  # left over from a previous gateway
    gateway = build_real_gateway(real_settings, adapters={APP: adapter})
    try:
        assert not running(adapter)
        assert gateway.lifecycle is not None
        assert stored(app_engine).controller_id == gateway.lifecycle.controller_id
    finally:
        gateway.close()
