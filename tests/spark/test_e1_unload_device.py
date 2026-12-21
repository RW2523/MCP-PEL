"""E1 on this DGX Spark with a model loaded: the collector sees the GPU work, and an operator's
unload request, carried out by the gateway's runner, stops MCP-PEL's own Ollama and frees it.

Starts and stops MCP-PEL's own Ollama container only (the approved device-test routine).
Opt-in: ``make spark-smoke``.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import timedelta

import pytest
from sqlalchemy import Engine, text

from pel_core.adapters import AppState, LifecycleManager
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.clock import utc_now
from pel_core.db.engine import make_engine
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.store import PostgresJobStore
from pel_core.settings import Settings
from pel_core.system import SystemProbe
from pel_core.system.commands import CommandRunner

pytestmark = pytest.mark.spark
GRANT = SignedGrant(grant_id="xg-device", key_id="k", body_canonical="{}", signature="s")


@pytest.fixture(scope="module")
def engines() -> Iterator[tuple[Engine, Engine]]:
    settings = Settings()
    app, migrator = make_engine(settings, "app"), make_engine(settings, "migrator")
    yield app, migrator
    with migrator.begin() as db:
        db.execute(text("DELETE FROM pel.operator_commands WHERE requested_by = 'user-e1-device'"))
    app.dispose()
    migrator.dispose()


def gpu_memory() -> int:
    reading = SystemProbe().gpu_processes()["memory"]
    assert reading.available
    return int(reading.value or 0)


def test_the_collector_sees_the_model_and_an_unload_frees_it(
    engines: tuple[Engine, Engine],
) -> None:
    app_engine, migrator = engines
    adapter = OllamaAdapter()
    lifecycle = LifecycleManager({adapter.manifest().id: adapter}, utc_now)
    app_id = adapter.manifest().id
    before = gpu_memory()
    lease = lifecycle.ensure_ready(app_id, "e1-device")
    try:
        answer = adapter.execute(
            "ollama.chat",
            {"model": "qwen4:35b-a3b", "max_tokens": 8,
             "messages": [{"role": "user", "content": "Reply with the word ready."}]},
            GRANT,
        )  # fmt: skip
        assert answer.output["text"]
        loaded = gpu_memory()
        assert loaded > before + 10_000  # MiB: the 35B model's weights are on the GPU
    finally:
        lifecycle.release(lease)

    command_id = f"cmd-{secrets.token_hex(16)}"
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.operator_commands (id, action, target, tenant_id, requested_by) "
            "VALUES (:id, 'unload_app', :app, 'tenant-synth-a', 'user-e1-device')"
        ), {"id": command_id, "app": app_id})  # fmt: skip
    runner = CommandRunner(app_engine, utc_now, lifecycle, None,
                           PostgresJobStore(app_engine, utc_now), timedelta(hours=24))  # fmt: skip
    assert runner.run_pending() >= 1
    with app_engine.connect() as db:
        status, outcome = db.execute(text(
            "SELECT status, outcome FROM pel.operator_commands WHERE id = :id"
        ), {"id": command_id}).one()  # fmt: skip
    assert (status, outcome) == ("done", "stopped")
    assert lifecycle.state(app_id) is AppState.STOPPED
    assert not adapter.health().healthy
    assert gpu_memory() < loaded - 10_000  # the memory came back
