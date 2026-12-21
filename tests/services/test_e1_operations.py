"""E1.3 against real PostgreSQL: storage quotas, and operator commands the gateway carries out.

The console only records a request; the gateway's runner carries it out (ADR-0020). An
application a job holds is never unloaded. The console's database role cannot mark a request
done, and a stale request expires instead of running late.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError
from starlette.testclient import TestClient

from pel_core.adapters import AppState, LifecycleManager
from pel_core.adapters.mock import MockAdapter
from pel_core.artifacts import ArtifactStore, QuotaExceeded
from pel_core.clock import utc_now
from pel_core.console.server import ConsoleServer, build_console
from pel_core.db.engine import make_engine
from pel_core.jobs.store import PostgresJobStore
from pel_core.settings import Settings
from pel_core.system.commands import CommandRunner
from tests.services.test_p3_artifacts import who
from tests.services.test_p8_console import Browser

pytestmark = pytest.mark.services
MIB = 2**20
APP = "mock-app"


def put(store: ArtifactStore, owner: Any, size: int) -> Any:
    return store.put(owner, b"x" * size, media_type="text/plain", label="L2",
                     ttl=timedelta(hours=1))  # fmt: skip


def person(migrator: Engine, label: str) -> Any:
    """A synthetic person no other test or run has used, so quotas start empty."""
    name = f"user-{label}-{secrets.token_hex(6)}"
    with migrator.begin() as db:
        db.execute(text("INSERT INTO pel.users (id, tenant_id, issuer, subject, kind) "
                        "VALUES (:id, 'tenant-synth-a', 'urn:test:quota', :id, 'human')"),
                   {"id": name})  # fmt: skip
    return who(user=name)


def live_bytes(engine: Engine) -> int:
    with engine.connect() as db:
        return int(db.execute(text(
            "SELECT coalesce(sum(size_bytes), 0) FROM pel.artifacts "
            "WHERE deleted_at IS NULL AND expires_at > now()")).scalar_one())  # fmt: skip


# --- quotas ---------------------------------------------------------------------------------------


def test_a_person_cannot_pass_their_quota_and_deleting_frees_it(
    app_engine: Engine, migrator: Engine, tmp_path: Path
) -> None:
    store = ArtifactStore(app_engine, tmp_path / "a", utc_now, quota_user_bytes=3 * MIB)
    owner = person(migrator, "quota")
    first = put(store, owner, 2 * MIB)
    with pytest.raises(QuotaExceeded):
        put(store, owner, 2 * MIB)
    put(store, person(migrator, "other"), 2 * MIB)  # someone else: their own quota
    assert store.delete(owner, first.id)
    put(store, owner, 2 * MIB)  # space is back
    assert not [p for p in (tmp_path / "a").iterdir() if p.name.startswith(".tmp-")]


def test_concurrent_writes_cannot_pass_a_quota_together(
    app_engine: Engine, migrator: Engine, tmp_path: Path
) -> None:
    store = ArtifactStore(app_engine, tmp_path / "b", utc_now, quota_user_bytes=3 * MIB)
    owner = person(migrator, "race")
    stored, refused = [], []
    barrier = threading.Barrier(8)

    def write() -> None:
        barrier.wait()
        try:
            stored.append(put(store, owner, MIB))
        except QuotaExceeded:
            refused.append(1)

    threads = [threading.Thread(target=write) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert (len(stored), len(refused)) == (3, 5)
    files = [p for p in (tmp_path / "b").iterdir() if p.is_file()]
    assert len(files) == 3  # refused writes left no file behind


def test_the_whole_store_has_a_quota_too(
    app_engine: Engine, migrator: Engine, tmp_path: Path
) -> None:
    room = live_bytes(app_engine) + MIB + MIB // 2
    store = ArtifactStore(app_engine, tmp_path / "c", utc_now, quota_total_bytes=room)
    put(store, person(migrator, "total-a"), MIB)
    with pytest.raises(QuotaExceeded):
        put(store, person(migrator, "total-b"), MIB)


# --- operator commands ----------------------------------------------------------------------------


@pytest.fixture
def lifecycle(app_engine: Engine) -> Iterator[LifecycleManager]:
    manager = LifecycleManager({APP: MockAdapter()}, utc_now)
    yield manager
    manager.stop_all()


@pytest.fixture
def clean_commands(migrator: Engine) -> Iterator[None]:
    with migrator.begin() as db:
        db.execute(text("DELETE FROM pel.operator_commands"))
    yield
    with migrator.begin() as db:
        db.execute(text("DELETE FROM pel.operator_commands"))


def runner(app_engine: Engine, lifecycle: LifecycleManager | None) -> CommandRunner:
    return CommandRunner(app_engine, utc_now, lifecycle, None, PostgresJobStore(app_engine, utc_now),
                         timedelta(hours=24))  # fmt: skip


def request(migrator: Engine, action: str, target: str = "", age: timedelta | None = None) -> str:
    command_id = f"cmd-{secrets.token_hex(16)}"
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.operator_commands (id, action, target, tenant_id, requested_by, "
            "requested_at) VALUES (:id, :a, :t, 'tenant-synth-a', 'user-operator-a', "
            "now() - CAST(:age AS interval))"
        ), {"id": command_id, "a": action, "t": target,
            "age": f"{int((age or timedelta()).total_seconds())} seconds"})  # fmt: skip
    return command_id


def result(engine: Engine, command_id: str) -> tuple[str, str | None, Any]:
    with engine.connect() as db:
        row = db.execute(text("SELECT status, outcome, counts FROM pel.operator_commands "
                              "WHERE id = :id"), {"id": command_id}).one()  # fmt: skip
    return row.status, row.outcome, row.counts


def test_an_app_a_job_holds_is_never_unloaded(
    app_engine: Engine, migrator: Engine, lifecycle: LifecycleManager, clean_commands: None
) -> None:
    lease = lifecycle.ensure_ready(APP, "job-holding-it")
    busy = request(migrator, "unload_app", APP)
    runner(app_engine, lifecycle).run_pending()
    assert result(app_engine, busy)[:2] == ("refused", "busy")
    assert lifecycle.state(APP) is AppState.READY
    lifecycle.release(lease)
    done = request(migrator, "unload_app", APP)
    runner(app_engine, lifecycle).run_pending()
    assert result(app_engine, done)[:2] == ("done", "stopped")
    assert lifecycle.state(APP) is AppState.STOPPED
    again = request(migrator, "unload_app", APP)
    runner(app_engine, lifecycle).run_pending()
    assert result(app_engine, again)[:2] == ("refused", "not_running")
    unknown = request(migrator, "unload_app", "no-such-app")
    runner(app_engine, lifecycle).run_pending()
    assert result(app_engine, unknown)[:2] == ("refused", "unknown_app")


def test_cleanup_runs_the_sweep_and_purge_and_stale_requests_expire(
    app_engine: Engine, migrator: Engine, clean_commands: None
) -> None:
    stale = request(migrator, "storage_cleanup", age=timedelta(minutes=6))
    assert runner(app_engine, None).run_pending() == 0
    assert result(app_engine, stale)[:2] == ("expired", "not_picked_up")
    fresh = request(migrator, "storage_cleanup")
    assert runner(app_engine, None).run_pending() == 1
    status, outcome, counts = result(app_engine, fresh)
    assert (status, outcome) == ("done", "cleaned")
    assert set(counts) == {"job_payloads_purged"}  # no artifact store in this runner


def test_the_console_role_can_ask_but_never_mark_done(
    real_settings: Settings, migrator: Engine, clean_commands: None
) -> None:
    console = make_engine(real_settings, "console", pool_size=1)
    try:
        command_id = f"cmd-{secrets.token_hex(16)}"
        with console.begin() as db:
            db.execute(text(
                "INSERT INTO pel.operator_commands (id, action, target, tenant_id, requested_by) "
                "VALUES (:id, 'storage_cleanup', '', 'tenant-synth-a', 'user-operator-a')"
            ), {"id": command_id})  # fmt: skip
        for statement in (
            "UPDATE pel.operator_commands SET status = 'done' WHERE id = :id",
            "DELETE FROM pel.operator_commands WHERE id = :id",
        ):
            with pytest.raises(ProgrammingError), console.begin() as db:
                db.execute(text(statement), {"id": command_id})
        with pytest.raises(ProgrammingError), console.begin() as db:
            db.execute(text(
                "INSERT INTO pel.operator_commands (id, action, tenant_id, requested_by, status) "
                "VALUES (:id, 'storage_cleanup', 't', 'u', 'done')"
            ), {"id": f"cmd-{secrets.token_hex(16)}"})  # fmt: skip
    finally:
        console.dispose()


@pytest.fixture(scope="module")
def server(real_settings: Settings) -> Iterator[ConsoleServer]:
    built = build_console(real_settings, static_dir=None)
    yield built
    built.close()


def test_operators_request_commands_and_data_roles_cannot(
    server: ConsoleServer, identities: dict[str, Any], clean_commands: None
) -> None:
    operator = Browser(server, identities, "operator-a")
    first = operator.post("/api/v1/commands/unload_app/ollama", {})
    assert first.status_code == 202
    assert operator.post("/api/v1/commands/unload_app/ollama", {}).status_code == 409
    assert operator.post("/api/v1/commands/storage_cleanup", {}).status_code == 202
    assert operator.post("/api/v1/commands/unload_app", {}).status_code == 400  # no target
    assert operator.post("/api/v1/commands/drop_tables", {}).status_code == 400
    assert operator.post("/api/v1/commands/storage_cleanup", {}, csrf=False).status_code == 403
    listed = operator.http.get("/api/v1/commands").json()["commands"]
    assert {(c["action"], c["status"]) for c in listed} == {
        ("unload_app", "pending"), ("storage_cleanup", "pending")}  # fmt: skip
    analyst = Browser(server, identities, "analyst-a")
    assert analyst.post("/api/v1/commands/storage_cleanup", {}).status_code == 403
    assert analyst.http.get("/api/v1/commands").status_code == 403
    bare = TestClient(server.app, base_url="http://127.0.0.1:8766")
    assert bare.post("/api/v1/commands/storage_cleanup").status_code in (401, 403)
