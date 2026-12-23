"""E2 against real PostgreSQL: priorities with aging, per-pool caps under concurrency,
backpressure, checkpoints across a crashed worker, revocation in a pool, and no duplicate side
effects (ADR-0021).

Each test uses pools no shipped capability uses (simulation, training) and its own capability
names, so other tests' jobs never interfere.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.jobs import Job, JobState, PostgresJobStore
from pel_core.jobs.grants import GrantVerifier
from pel_core.jobs.pools import PoolConfig
from pel_core.jobs.store import JobRefused
from pel_core.jobs.worker import Worker, mock_long_task, save_checkpoint
from pel_core.settings import Settings
from tests.services.conftest import new_grant
from tests.services.test_p3_grants import CAP, LEASE, ShiftClock, issuer_for, owner

pytestmark = pytest.mark.services
SIM, TRAIN = "simulation", "training"


def config(**pools: dict[str, int]) -> PoolConfig:
    return PoolConfig.model_validate({
        "id": "worker_pools_test", "version": 1, "aging_seconds": 60,
        "pools": pools or {SIM: {"workers": 1, "max_running": 1, "max_queued": 50}},
        "capabilities": {},
    })  # fmt: skip


def with_caps(pools: PoolConfig, mapping: dict[str, tuple[str, int]]) -> PoolConfig:
    # Synthetic capabilities that touch nothing, so they may be re-run after a lost worker (R3).
    caps = {name: {"pool": pool, "priority": prio, "deadline_seconds": 600,
                   "replay_after_worker_loss": True}
            for name, (pool, prio) in mapping.items()}  # fmt: skip
    return PoolConfig.model_validate(pools.model_dump() | {"capabilities": caps})


@pytest.fixture
def clean(migrator: Engine) -> Iterator[None]:
    def cancel() -> None:
        with migrator.begin() as db:
            db.execute(text(
                "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, "
                "lease_expires_at = NULL WHERE (pool IN ('simulation', 'training') "
                "OR capability = 'mock_long_task') "
                "AND state NOT IN ('succeeded', 'failed', 'canceled', 'timed_out')"))  # fmt: skip

    cancel()
    yield
    cancel()


def submit(store: PostgresJobStore, capability: str, **kwargs: Any) -> Job:
    return store.submit(owner(**kwargs), capability, {"n": secrets.token_hex(4)},
                        side_effect="none", idempotency_key=f"e2-{secrets.token_hex(8)}")  # fmt: skip


def names(prefix: str) -> tuple[str, str]:
    run = secrets.token_hex(4)
    return f"e2_{run}_{prefix}_low", f"e2_{run}_{prefix}_high"


# --- stamping and priority ------------------------------------------------------------------------


def test_pool_and_priority_are_stamped_from_the_file_and_high_goes_first(
    app_engine: Engine, clean: None
) -> None:
    low, high = names("prio")
    pools = with_caps(config(), {low: (SIM, 2), high: (SIM, 8)})
    store = PostgresJobStore(app_engine, ShiftClock(), pools=pools)
    first = submit(store, low)
    second = submit(store, high)
    assert (first.pool, first.priority, second.priority) == (SIM, 2, 8)
    claimed = store.claim("w", [low, high], LEASE, pool=SIM)
    assert claimed is not None
    assert claimed.id == second.id  # submitted later, but higher priority


def test_a_waiting_low_priority_job_rises_and_cannot_starve(
    app_engine: Engine, clean: None
) -> None:
    low, high = names("aging")
    pools = with_caps(config(**{SIM: {"workers": 1, "max_running": 5, "max_queued": 50}}),
                      {low: (SIM, 2), high: (SIM, 6)})  # fmt: skip
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock, pools=pools)
    old = submit(store, low)
    clock.advance(seconds=5 * 60 + 1)  # 5 aging steps of 60 s: 2 + 5 = 7 > 6
    submit(store, high)
    claimed = store.claim("w", [low, high], LEASE, pool=SIM)
    assert claimed is not None
    assert claimed.id == old.id


# --- caps and backpressure ------------------------------------------------------------------------


def test_a_pool_at_its_cap_queues_and_never_overcommits(app_engine: Engine, clean: None) -> None:
    cap = names("cap")[0]
    pools = with_caps(config(**{SIM: {"workers": 2, "max_running": 2, "max_queued": 50}}),
                      {cap: (SIM, 5)})  # fmt: skip
    store = PostgresJobStore(app_engine, ShiftClock(), pools=pools)
    for _ in range(8):
        submit(store, cap)
    got: list[Job] = []
    barrier = threading.Barrier(8)

    def claim(index: int) -> None:
        barrier.wait()
        job = store.claim(f"w{index}", [cap], LEASE, pool=SIM)
        if job is not None:
            got.append(job)

    threads = [threading.Thread(target=claim, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(got) == 2
    assert store.running_in_pool(SIM) == 2
    store.finish(got[0], got[0].lease_owner or "", JobState.SUCCEEDED, result={})
    assert store.claim("w-next", [cap], LEASE, pool=SIM) is not None  # room again


def test_a_full_pool_refuses_new_jobs_until_one_finishes(app_engine: Engine, clean: None) -> None:
    cap = names("full")[0]
    pools = with_caps(config(**{SIM: {"workers": 1, "max_running": 1, "max_queued": 2}}),
                      {cap: (SIM, 5)})  # fmt: skip
    store = PostgresJobStore(app_engine, ShiftClock(), pools=pools)
    submit(store, cap)
    submit(store, cap)
    with pytest.raises(JobRefused, match="pool_full"):
        submit(store, cap)
    job = store.claim("w", [cap], LEASE, pool=SIM)
    assert job is not None
    store.finish(job, "w", JobState.SUCCEEDED, result={})
    submit(store, cap)  # room again


def test_pools_are_independent(app_engine: Engine, clean: None) -> None:
    sim, train = names("independent")
    pools = with_caps(config(**{SIM: {"workers": 1, "max_running": 1, "max_queued": 50},
                                TRAIN: {"workers": 1, "max_running": 1, "max_queued": 50}}),
                      {sim: (SIM, 5), train: (TRAIN, 5)})  # fmt: skip
    store = PostgresJobStore(app_engine, ShiftClock(), pools=pools)
    submit(store, sim)
    submit(store, sim)
    submit(store, train)
    assert store.claim("a", [sim, train], LEASE, pool=SIM) is not None
    assert store.claim("b", [sim, train], LEASE, pool=SIM) is None  # simulation is at its cap
    other = store.claim("c", [sim, train], LEASE, pool=TRAIN)
    assert other is not None  # a busy pool does not block another
    assert other.capability == train


# --- checkpoints, crashes and side effects --------------------------------------------------------


def test_a_checkpoint_survives_a_crashed_worker_and_a_lost_lease_cannot_write(
    app_engine: Engine, clean: None
) -> None:
    cap = names("ckpt")[0]
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock, pools=with_caps(config(), {cap: (SIM, 5)}))
    submit(store, cap)
    first = store.claim("crashed", [cap], LEASE, pool=SIM)
    assert first is not None
    assert store.save_checkpoint(first, "crashed", {"step": 3})
    with pytest.raises(ValueError, match="too large"):
        store.save_checkpoint(first, "crashed", {"blob": "x" * 70_000})
    clock.advance(seconds=LEASE.total_seconds() + 1)  # the worker died: its lease runs out
    store.reconcile()
    clock.advance(minutes=5)
    second = store.claim("survivor", [cap], LEASE, pool=SIM)
    assert second is not None
    assert (second.id, second.checkpoint) == (first.id, {"step": 3})
    assert not store.save_checkpoint(first, "crashed", {"step": 99})  # fenced out
    assert store.save_checkpoint(second, "survivor", {"step": 4})


def test_a_job_with_a_side_effect_is_not_rerun_after_a_crash(
    app_engine: Engine, clean: None
) -> None:
    cap = names("effect")[0]
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock, pools=with_caps(config(), {cap: (SIM, 5)}))
    job = store.submit(owner(), cap, {"n": 1}, side_effect="private_write",
                       idempotency_key=f"e2-{secrets.token_hex(8)}")  # fmt: skip
    claimed = store.claim("crashed", [cap], LEASE, pool=SIM)
    assert claimed is not None
    store.save_checkpoint(claimed, "crashed", {"step": 1})
    clock.advance(seconds=LEASE.total_seconds() + 1)
    store.reconcile()
    clock.advance(minutes=5)
    assert store.claim("survivor", [cap], LEASE, pool=SIM) is None
    with app_engine.connect() as db:
        state = db.execute(text("SELECT state FROM pel.jobs WHERE id = :id"),
                           {"id": job.id}).scalar_one()  # fmt: skip
    assert state == "failed"


class Resuming:
    """A handler that can resume: it reads the checkpoint and saves the next step."""

    def __init__(self) -> None:
        self.seen: list[Mapping[str, Any] | None] = []

    def __call__(self, job: Job, should_cancel: Any) -> Mapping[str, Any]:
        self.seen.append(job.checkpoint)
        start = int((job.checkpoint or {}).get("step", 0))
        assert save_checkpoint({"step": start + 1})
        return {"value": start + 1}


def test_a_worker_hands_checkpoints_to_handlers_that_support_them(
    app_engine: Engine, clean: None, migrator: Engine
) -> None:
    clock = ShiftClock()
    pools = with_caps(config(), {CAP: (SIM, 5)})
    store = PostgresJobStore(app_engine, clock, pools=pools)
    job = submit(store, CAP)
    with migrator.begin() as db:  # as if an earlier, crashed attempt had saved step 2
        db.execute(text("UPDATE pel.jobs SET checkpoint = '{\"step\": 2}' WHERE id = :id"),
                   {"id": job.id})  # fmt: skip
    handler = Resuming()
    issuer = issuer_for(app_engine, clock)
    worker = Worker(store, "w-resume", {CAP: handler}, issuer=issuer,
                    verifier=GrantVerifier({issuer.key_id: issuer.public_key}, clock),
                    heartbeat_every=0.05, pool=SIM)  # fmt: skip
    done = worker.run_once()
    assert done is not None
    assert (done.state, done.result) == (JobState.SUCCEEDED, {"value": 3})
    assert handler.seen == [{"step": 2}]
    with app_engine.connect() as db:
        saved = db.execute(text("SELECT checkpoint FROM pel.jobs WHERE id = :id"),
                           {"id": job.id}).scalar_one()  # fmt: skip
    assert saved == {"step": 3}
    with pytest.raises(RuntimeError, match="outside a job attempt"):
        save_checkpoint({"step": 1})


def test_a_pool_worker_waits_while_its_memory_floor_is_not_met(
    app_engine: Engine, clean: None
) -> None:
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock, pools=with_caps(config(), {CAP: (SIM, 5)}))
    submit(store, CAP)
    issuer = issuer_for(app_engine, clock)
    floor_met = [False]
    worker = Worker(store, "w-mem", {CAP: mock_long_task}, issuer=issuer,
                    verifier=GrantVerifier({issuer.key_id: issuer.public_key}, clock),
                    pool=SIM, can_claim=lambda: floor_met[0])  # fmt: skip
    assert worker.run_once() is None
    assert store.running_in_pool(SIM) == 0  # nothing was claimed
    floor_met[0] = True
    done = worker.run_once()
    assert done is not None
    assert done.state is JobState.SUCCEEDED


# --- revocation -----------------------------------------------------------------------------------


def test_revocation_stops_running_and_queued_jobs_in_a_pool(
    app_engine: Engine, migrator: Engine, clean: None
) -> None:
    from pel_core.cli import revoke_grant

    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock, pools=with_caps(
        config(**{SIM: {"workers": 2, "max_running": 2, "max_queued": 50}}), {CAP: (SIM, 5)}))  # fmt: skip
    grant_id = new_grant(migrator, "user-analyst-a")
    ctx = owner(grant_id)
    running = store.submit(ctx, CAP, {"duration_ms": 5000, "value": 1}, side_effect="none",
                           idempotency_key=f"e2-{secrets.token_hex(8)}")  # fmt: skip
    issuer = issuer_for(app_engine, clock)

    def worker(name: str) -> Worker:
        return Worker(store, name, {CAP: mock_long_task}, issuer=issuer,
                      verifier=GrantVerifier({issuer.key_id: issuer.public_key}, clock),
                      heartbeat_every=0.05, reauthorize_every=0.2, pool=SIM)  # fmt: skip

    results: list[Job | None] = []
    thread = threading.Thread(target=lambda: results.append(worker("w-run").run_once()))
    thread.start()
    deadline = time.monotonic() + 10
    while store.running_in_pool(SIM) == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    queued = store.submit(ctx, CAP, {"duration_ms": 20, "value": 2}, side_effect="none",
                          idempotency_key=f"e2-{secrets.token_hex(8)}")  # fmt: skip
    assert revoke_grant(migrator, grant_id)
    thread.join(timeout=15)
    later = worker("w-next").run_once()
    assert results[0] is not None
    assert (results[0].id, results[0].state) == (running.id, JobState.FAILED)
    assert later is not None
    assert (later.id, later.state, later.error_code) == (queued.id, JobState.FAILED,
                                                         "not_authorized")  # fmt: skip


# --- the real gateway -----------------------------------------------------------------------------


def test_the_real_gateway_stamps_pools_and_refuses_a_bad_pool_file(
    real_settings: Settings, tmp_path: Path
) -> None:
    from pel_core.gateway.app import StartupError, build_real_gateway

    gateway = build_real_gateway(real_settings)
    try:
        assert gateway.jobs.pools is not None
        job = gateway.jobs.submit(owner(), CAP, {"duration_ms": 10, "value": 1},
                                  side_effect="none", idempotency_key=f"e2-{secrets.token_hex(8)}")  # fmt: skip
        assert (job.pool, job.priority) == ("cpu", 5)
    finally:
        gateway.close()
    bad = tmp_path / "worker_pools_v1.toml"
    bad.write_text(Path("pools/worker_pools_v1.toml").read_text().replace(
        'ask = { pool = "llm", priority = 7, deadline_seconds = 1200 }\n', ""))  # fmt: skip
    with pytest.raises(StartupError, match="worker pool file"):
        build_real_gateway(real_settings.model_copy(update={"pool_file": bad}))
