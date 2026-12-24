"""E6 (ADR-0028) against the real stack: the operator sees and steers the gateway's job workers.

- The console only records scale, drain and restart requests; the gateway carries them out
  between jobs, within the pool file's worker count. A drained pool holds its jobs queued, and
  scaling back runs them: one job lifecycle in both modes.
- The console's database role can ask but never write worker state or mark a request done.
- Views and requests are for operators only; data roles get 403.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from starlette.testclient import TestClient

from pel_core.console.server import ConsoleServer, build_console
from pel_core.db.engine import make_engine
from pel_core.jobs import JobState
from pel_core.settings import Settings
from tests.services.test_p3_grants import CAP, owner
from tests.services.test_p8_console import Browser

pytestmark = pytest.mark.services


@pytest.fixture
def clean(migrator: Engine) -> Iterator[None]:
    def reset() -> None:
        with migrator.begin() as db:
            db.execute(text("DELETE FROM pel.operator_commands"))
            db.execute(text(
                "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, "
                "lease_expires_at = NULL WHERE capability = 'mock_long_task' "
                "AND state NOT IN ('succeeded', 'failed', 'canceled', 'timed_out')"))  # fmt: skip

    reset()
    yield
    reset()


def ask(migrator: Engine, action: str, target: str, amount: int | None = None) -> str:
    command_id = f"cmd-{secrets.token_hex(16)}"
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.operator_commands (id, action, target, amount, tenant_id, "
            "requested_by) VALUES (:id, :a, :t, :n, 'tenant-synth-a', 'user-operator-a')"
        ), {"id": command_id, "a": action, "t": target, "n": amount})  # fmt: skip
    return command_id


def until(check: Callable[[], Any], seconds: float = 20.0) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.2)
    raise AssertionError("timed out")


def outcome(engine: Engine, command_id: str) -> tuple[str, str] | None:
    with engine.connect() as db:
        row = db.execute(text("SELECT status, outcome FROM pel.operator_commands WHERE id = :id"),
                         {"id": command_id}).one()  # fmt: skip
    return None if row.status == "pending" else (row.status, row.outcome)


def worker_row(engine: Engine, name: str) -> Any:
    with engine.connect() as db:
        return db.execute(text("SELECT * FROM pel.worker_status WHERE name = :n"),
                          {"n": name}).first()  # fmt: skip


def test_a_drained_pool_holds_its_jobs_and_scaling_back_runs_them(
    real_settings: Settings, migrator: Engine, clean: None
) -> None:
    from pel_core.gateway.app import build_real_gateway

    gateway = build_real_gateway(real_settings)
    gateway.start_worker(poll_seconds=0.05)
    try:
        control = gateway.worker_control
        assert control is not None
        assert {"cpu-1", "cpu-2", "llm-1"} <= set(control.slots)
        until(lambda: worker_row(migrator, "cpu-2"))
        too_many = ask(migrator, "scale_workers", "cpu", 3)
        assert until(lambda: outcome(migrator, too_many)) == ("refused", "above_pool_file")
        drained = ask(migrator, "scale_workers", "cpu", 0)
        assert until(lambda: outcome(migrator, drained)) == ("done", "scaled")
        job = gateway.jobs.submit(owner(), CAP, {"duration_ms": 10, "value": 6},
                                  side_effect="none", idempotency_key=f"e6-{secrets.token_hex(8)}")  # fmt: skip
        time.sleep(2.0)

        def state() -> JobState | None:
            found = gateway.jobs.get_for_owner(owner(), job.id)
            return None if found is None else found.state

        assert state() is JobState.QUEUED  # nobody in the pool claims
        assert until(lambda: (r := worker_row(migrator, "cpu-1")) and r.state == "draining", 10)
        back = ask(migrator, "scale_workers", "cpu", 2)
        assert until(lambda: outcome(migrator, back)) == ("done", "scaled")
        assert until(lambda: state() is JobState.SUCCEEDED)
        drain = ask(migrator, "drain_worker", "cpu-2")
        restart = ask(migrator, "restart_worker", "cpu-2")
        unknown = ask(migrator, "restart_worker", "gpu-9")
        assert until(lambda: outcome(migrator, drain)) == ("done", "draining")
        assert until(lambda: outcome(migrator, restart)) == ("done", "restart_requested")
        assert until(lambda: outcome(migrator, unknown)) == ("refused", "unknown_worker")
        assert until(lambda: (r := worker_row(migrator, "cpu-2")) and r.restarts == 1
                     and r.state == "idle")  # fmt: skip

        def ran_it() -> Any:
            rows = [worker_row(migrator, name) for name in ("cpu-1", "cpu-2")]
            return next((r for r in rows if r is not None and r.jobs_done >= 1), None)

        done = until(ran_it)
        assert done.jobs_failed == 0
        assert done.busy_seconds > 0
    finally:
        gateway.close()
    assert worker_row(migrator, "cpu-1").state == "stopped"


def test_the_console_role_can_ask_but_never_steer_workers_itself(
    real_settings: Settings, migrator: Engine, clean: None
) -> None:
    console = make_engine(real_settings, "console", pool_size=1)
    try:
        with console.begin() as db:
            db.execute(text(
                "INSERT INTO pel.operator_commands (id, action, target, amount, tenant_id, "
                "requested_by) VALUES (:id, 'scale_workers', 'cpu', 1, 'tenant-synth-a', "
                "'user-operator-a')"), {"id": f"cmd-{secrets.token_hex(16)}"})  # fmt: skip
        for action, target, amount in (("scale_workers", "cpu", None), ("scale_workers", "cpu", 65),
                                       ("drain_worker", "", None), ("drain_worker", "cpu-1", 1),
                                       ("kill_worker", "cpu-1", None)):  # fmt: skip
            with pytest.raises(IntegrityError), console.begin() as db:
                db.execute(text(
                    "INSERT INTO pel.operator_commands (id, action, target, amount, tenant_id, "
                    "requested_by) VALUES (:id, :a, :t, :n, 'tenant-synth-a', 'u')"
                ), {"id": f"cmd-{secrets.token_hex(16)}", "a": action, "t": target,
                    "n": amount})  # fmt: skip
        for statement in (
            "UPDATE pel.worker_status SET state = 'idle'",
            "DELETE FROM pel.worker_status",
            "INSERT INTO pel.worker_status (name, gateway_id, state, started_at, last_seen) "
            "VALUES ('cpu-9', 'x', 'idle', now(), now())",
            "UPDATE pel.operator_commands SET amount = 0",
        ):
            with pytest.raises(ProgrammingError), console.begin() as db:
                db.execute(text(statement))
    finally:
        console.dispose()


@pytest.fixture(scope="module")
def server(real_settings: Settings) -> Iterator[ConsoleServer]:
    built = build_console(real_settings, static_dir=None)
    yield built
    built.close()


def test_operators_see_and_steer_orchestration_and_data_roles_cannot(
    server: ConsoleServer, identities: dict[str, Any], clean: None
) -> None:
    operator = Browser(server, identities, "operator-a")
    status = operator.http.get("/api/v1/orchestrator").json()
    assert status["mode"] in ("standalone", "k3s")
    assert status["docker"]["available"] is True
    assert status["apps"]["ollama"] in ("docker", "k3s")
    for part in ("nodes", "workers", "containers", "workloads", "metrics"):
        assert operator.http.get(f"/api/v1/orchestrator/{part}").status_code == 200, part
    containers = operator.http.get("/api/v1/orchestrator/containers").json()["docker"]
    assert {"mcp-pel-postgres", "mcp-pel-keycloak"} <= {c["name"] for c in containers}
    assert all(c["name"].startswith("mcp-pel-") for c in containers)
    detail = operator.http.get("/api/v1/orchestrator/containers/mcp-pel-postgres")
    assert detail.status_code == 200
    assert detail.json()["state"] == "running"
    assert "PASSWORD" not in detail.text
    assert "Env" not in detail.text
    assert operator.http.get("/api/v1/orchestrator/containers/echomind-x").status_code == 404
    assert operator.http.get("/api/v1/orchestrator/secrets").status_code == 404
    workloads = operator.http.get("/api/v1/orchestrator/workloads").json()["workloads"]
    assert {w["app_id"] for w in workloads} == {
        "ollama", "vllm-qwen4", "comfyui", "vllm-qwen36", "trtllm-qwen3-8b",  # F2 (ADR-0034)
    }  # fmt: skip

    assert operator.post("/api/v1/commands/scale_workers/cpu/1", {}).status_code == 202
    assert operator.post("/api/v1/commands/drain_worker/cpu-2", {}).status_code == 202
    assert operator.post("/api/v1/commands/restart_worker/llm-1", {}).status_code == 202
    for bad in ("scale_workers/cpu", "scale_workers/cpu/65", "drain_worker", "drain_worker/x/1",
                "restart_worker/Bad_Name", "storage_cleanup/x"):  # fmt: skip
        assert operator.post(f"/api/v1/commands/{bad}", {}).status_code in (400, 404), bad
    assert operator.post("/api/v1/commands/drain_worker/cpu-1", {}, csrf=False).status_code == 403
    listed = operator.http.get("/api/v1/commands").json()["commands"]
    assert ("scale_workers", "cpu", 1) in {(c["action"], c["target"], c["amount"]) for c in listed}

    analyst = Browser(server, identities, "analyst-a")
    assert analyst.http.get("/api/v1/orchestrator").status_code == 403
    assert analyst.http.get("/api/v1/orchestrator/containers").status_code == 403
    assert analyst.post("/api/v1/commands/drain_worker/cpu-1", {}).status_code == 403
    bare = TestClient(server.app, base_url="http://127.0.0.1:8766")
    assert bare.get("/api/v1/orchestrator").status_code in (401, 403)
