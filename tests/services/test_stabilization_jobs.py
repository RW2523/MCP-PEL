"""Stabilization regressions for the job store (R01, R02, R12), against real PostgreSQL.

R01: a job canceled while it waits for memory ends as canceled at once. Before the fix the
     worker's ``defer`` tried the illegal move cancel_requested -> retry_wait, the error escaped,
     and the job stayed until its lease expired.
R02: giving a job back for a memory wait never reuses a fencing token (attempt number).
R12: fair claiming counts real starts, not heartbeats.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.jobs import GrantVerifier, JobState, PostgresJobStore, Worker, mock_long_task
from pel_core.jobs.store import StaleLease
from pel_core.resources import Reservation
from tests.services.test_p3_grants import ShiftClock, issuer_for, owner

pytestmark = pytest.mark.services
CAP = "mock_long_task"


@pytest.fixture
def clean(migrator: Engine) -> None:
    with migrator.begin() as db:
        db.execute(text(
            "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, lease_expires_at = NULL "
            "WHERE state NOT IN ('succeeded', 'failed', 'canceled', 'timed_out')"))  # fmt: skip


def submit(store: PostgresJobStore, ctx: Any = None, ms: int = 20) -> Any:
    return store.submit(
        ctx or owner(), CAP, {"duration_ms": ms, "value": secrets.randbelow(10**6)},
        side_effect="none", idempotency_key=f"stab-{secrets.token_hex(8)}",
    )  # fmt: skip


def test_store_cancel_during_a_memory_wait_ends_canceled(app_engine: Engine, clean: None) -> None:
    store = PostgresJobStore(app_engine, ShiftClock())
    job = submit(store)
    claimed = store.claim("worker-r01", [CAP], timedelta(seconds=30))
    assert claimed is not None
    assert claimed.id == job.id
    asked = store.request_cancel(owner(), job.id)
    assert asked is not None
    assert asked.state is JobState.CANCEL_REQUESTED
    ended = store.defer(claimed, "worker-r01", timedelta(seconds=1), "waiting_for_memory")
    assert ended.state is JobState.CANCELED
    assert ended.lease_owner is None
    assert store.events(job.id)[-1][1] == "canceled"


class CancelWhileWaiting:
    """A memory ledger with no room, whose owner cancels the job while it waits."""

    def __init__(self, store: PostgresJobStore, job_id: str) -> None:
        self.store, self.job_id = store, job_id

    def reserve(self, kind: str, holder: str, mib: int, ttl: Any) -> Reservation | None:
        self.store.request_cancel(owner(), self.job_id)
        return None

    def renew(self, *_: Any) -> bool:
        return True

    def release(self, reservation: Reservation, reason: str = "released") -> None:
        raise AssertionError("nothing was reserved")


def test_worker_cancel_during_a_memory_wait_ends_canceled(app_engine: Engine, clean: None) -> None:
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock)
    issuer = issuer_for(app_engine, clock)
    job = submit(store)
    worker = Worker(
        store,
        "worker-r01w",
        {CAP: mock_long_task},
        issuer=issuer,
        verifier=GrantVerifier({issuer.key_id: issuer.public_key}, clock),
        heartbeat_every=0.05,
        resources=CancelWhileWaiting(store, job.id),  # type: ignore[arg-type]
        resource_wait=timedelta(seconds=30),
    )
    result = worker.run_once()  # before the fix: IllegalTransition escaped here
    assert result is not None
    assert result.state is JobState.CANCELED
    current = store.get_for_owner(owner(), job.id)
    assert current is not None
    assert current.state is JobState.CANCELED


def test_a_memory_wait_never_reuses_a_fencing_token(app_engine: Engine, clean: None) -> None:
    store = PostgresJobStore(app_engine, ShiftClock())
    job = submit(store)
    first = store.claim("worker-r02", [CAP], timedelta(seconds=30))
    assert first is not None
    assert first.attempts == 1
    waited = store.defer(first, "worker-r02", timedelta(0), "waiting_for_memory")
    assert waited.state is JobState.RETRY_WAIT
    assert waited.attempts == 1  # never lowered
    assert waited.deferrals == 1  # the wait is counted apart, not as a real attempt
    assert waited.real_attempts == 0
    second = store.claim("worker-r02", [CAP], timedelta(seconds=30))
    assert second is not None
    assert second.id == job.id
    assert second.attempts == 2  # a new token: the old attempt's finish is fenced out
    assert second.real_attempts == 1
    with pytest.raises(StaleLease):
        store.finish(first, "worker-r02", JobState.SUCCEEDED, result={"x": 1})
    store.request_cancel(owner(), job.id)


def fresh_people(migrator: Engine, tenant: str) -> tuple[str, str]:
    """Two people no other test or run has used: shifted test clocks elsewhere leave job events
    dated in the future, which would count as recent starts for the shared synthetic users."""
    run = secrets.token_hex(6)
    names = (f"user-fair-a-{run}", f"user-fair-b-{run}")
    with migrator.begin() as db:
        for name in names:
            db.execute(
                text("INSERT INTO pel.users (id, tenant_id, issuer, subject, kind) "
                     "VALUES (:id, :t, 'urn:test:fairness', :id, 'human')"),
                {"id": name, "t": tenant},
            )  # fmt: skip
    return names


def test_fair_claiming_counts_starts_not_heartbeats(
    app_engine: Engine, migrator: Engine, clean: None
) -> None:
    """A job started long ago and still heartbeating is not a recent start."""
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock)
    a, b = fresh_people(migrator, owner().tenant_id)
    me = owner().model_copy(update={"user_id": a})
    other = owner().model_copy(update={"user_id": b})
    old = submit(store, me, ms=60_000)
    running = store.claim("worker-r12", [CAP], timedelta(hours=1))
    assert running is not None
    assert running.id == old.id
    clock.advance(minutes=20)  # the start leaves the fairness window
    assert not store.heartbeat(running, "worker-r12", timedelta(hours=1))  # a recent update
    mine = submit(store, me)
    theirs = submit(store, other)
    nxt = store.claim("worker-r12", [CAP], timedelta(seconds=30))
    assert nxt is not None
    # Neither person started anything in the window, so the older request goes first.
    # Before the fix the heartbeat counted as a start and the colleague jumped ahead.
    assert nxt.id == mine.id
    for ctx, job in ((me, old), (me, mine), (other, theirs)):
        store.request_cancel(ctx, job.id)


def test_a_repeat_with_the_same_key_is_never_refused_at_the_limit(
    app_engine: Engine, clean: None
) -> None:
    """R55 (second audit): concurrent submits with one key both went through admission, so the
    repeat could be refused at the limit although it creates nothing."""
    import threading

    from pel_core.jobs.store import JobLimits, JobRefused

    store = PostgresJobStore(app_engine, ShiftClock(), JobLimits(per_user=1, per_tenant=50))
    key = f"stab-r55-{secrets.token_hex(6)}"
    arguments = {"duration_ms": 20, "value": 5}
    outcomes: list[str] = []
    lock = threading.Lock()

    def submit_once() -> None:
        try:
            job = store.submit(owner(), CAP, arguments, side_effect="none", idempotency_key=key)
            with lock:
                outcomes.append(job.id)
        except JobRefused:
            with lock:
                outcomes.append("refused")

    for _ in range(5):
        threads = [threading.Thread(target=submit_once) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert "refused" not in outcomes
    assert len(set(outcomes)) == 1  # every call got the same job
    store.request_cancel(owner(), outcomes[0])
