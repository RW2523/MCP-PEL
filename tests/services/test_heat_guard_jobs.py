"""Heat guard against PostgreSQL: a hot Spark holds GPU jobs in the queue and stops a running one.

Before the guard, a video job kept the GPU at 96 % while the board passed 95 °C until the Spark
powered off (2026-12-25). Now the job fails as ``overheated`` within a heartbeat, and the pool
claims nothing new until the Spark has cooled.
"""

from __future__ import annotations

import secrets
import threading
import time
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.jobs import Job, JobState, PostgresJobStore
from pel_core.jobs.worker import Canceled
from pel_core.system.heat import HeatGuard
from tests.services.test_p3_jobs import CAP, _quiet_queue, clock, ctx, make_worker, store
from tests.services.test_p3_jobs import _grants as _grants

pytestmark = pytest.mark.services
__all__ = ["_quiet_queue", "clock", "store"]


class Board:
    def __init__(self, celsius: float) -> None:
        self.celsius = celsius

    def guard(self) -> HeatGuard:
        return HeatGuard(read_gpu=lambda: None, read_zones=lambda: self.celsius, read_every=0.0)


def _gpu_work(job: Job, should_cancel: Any) -> dict[str, int]:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if should_cancel():
            raise Canceled
        time.sleep(0.02)
    return {"value": 1}


def _settle(migrator: Engine, job_id: str) -> None:
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, "
                        "lease_expires_at = NULL WHERE id = :j AND state NOT IN "
                        "('succeeded', 'failed', 'canceled', 'timed_out')"), {"j": job_id})  # fmt: skip


def test_a_running_gpu_job_stops_when_the_spark_gets_too_hot(
    store: PostgresJobStore, migrator: Engine
) -> None:
    board = Board(70.0)
    guard = board.guard()
    capability = CAP
    job = store.submit(ctx(), capability, {"n": 1}, side_effect="none",
                           idempotency_key=f"k-{secrets.token_hex(8)}")  # fmt: skip
    worker = make_worker(store, f"w-{secrets.token_hex(4)}", {capability: _gpu_work})
    worker.overheated = guard.must_stop
    runner = threading.Thread(target=worker.run_once)
    runner.start()
    try:
        time.sleep(0.4)
        running = store.get_for_owner(ctx(), job.id)
        assert running is not None
        assert running.state is JobState.RUNNING
        started = time.monotonic()
        board.celsius = 94.0
        runner.join(timeout=10)
        assert not runner.is_alive()
        assert time.monotonic() - started < 3
        after = store.get_for_owner(ctx(), job.id)
        assert after is not None
        assert after.state is JobState.FAILED
        assert after.error_code == "overheated"  # not re-run: it would heat the Spark again
    finally:
        _settle(migrator, job.id)


def test_a_hot_spark_claims_no_new_gpu_job_until_it_cools(
    store: PostgresJobStore, migrator: Engine
) -> None:
    board = Board(83.0)
    guard = board.guard()
    capability = CAP
    job = store.submit(ctx(), capability, {"n": 2}, side_effect="none",
                           idempotency_key=f"k-{secrets.token_hex(8)}")  # fmt: skip
    worker = make_worker(store, f"w-{secrets.token_hex(4)}",
                         {capability: lambda job, cancel: {"value": 2}})  # fmt: skip
    worker.can_claim = guard.admits
    try:
        assert worker.run_once() is None
        board.celsius = 77.0  # below hold, not yet below cool
        assert worker.run_once() is None
        waiting = store.get_for_owner(ctx(), job.id)
        assert waiting is not None
        assert waiting.state is JobState.QUEUED
        board.celsius = 70.0
        done = worker.run_once()
        assert done is not None
        assert done.id == job.id
        assert done.state is JobState.SUCCEEDED
    finally:
        _settle(migrator, job.id)
