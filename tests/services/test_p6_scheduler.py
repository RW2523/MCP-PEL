"""P6.2 scheduler: admission limits, fair claiming and overload (G07), against real PostgreSQL."""

from __future__ import annotations

import secrets
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.jobs import GrantVerifier, JobState, PostgresJobStore, Worker, mock_long_task
from pel_core.jobs.store import JobLimits, JobRefused
from pel_core.resources import Reservation
from tests.services.conftest import LiveReal, Tokens
from tests.services.test_p3_grants import ShiftClock, issuer_for, owner

pytestmark = pytest.mark.services
CAP = "mock_long_task"


@pytest.fixture
def clean(migrator: Engine) -> None:
    with migrator.begin() as db:
        db.execute(text(
            "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, lease_expires_at = NULL "
            "WHERE state NOT IN ('succeeded', 'failed', 'canceled', 'timed_out')"))  # fmt: skip


def submit(store: PostgresJobStore, ctx: Any = None, key: str | None = None, ms: int = 20) -> Any:
    return store.submit(
        ctx or owner(), CAP, {"duration_ms": ms, "value": secrets.randbelow(10**6)},
        side_effect="none", idempotency_key=key or f"s-{secrets.token_hex(8)}",
    )  # fmt: skip


def test_admission_limits_per_person_and_per_tenant(app_engine: Engine, clean: None) -> None:
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock, JobLimits(per_user=3, per_tenant=4))
    keys = [f"keep-{i}-{secrets.token_hex(4)}" for i in range(2)]
    kept = [submit(store, key=key) for key in keys]
    repeat = {"duration_ms": 1, "value": 7}
    kept.append(store.submit(owner(), CAP, repeat, side_effect="none"))  # keyless: 3 of 3
    with pytest.raises(JobRefused, match="user_limit"):
        submit(store)
    # A repeat creates nothing new, so it is never refused at the limit: neither the same
    # key again, nor an identical unfinished request without a key.
    again = store.submit(owner(), CAP, kept[0].request, side_effect="none", idempotency_key=keys[0])
    assert again.id == kept[0].id
    assert store.submit(owner(), CAP, repeat, side_effect="none").id == kept[2].id
    colleague = owner().model_copy(update={"user_id": "user-employee-a"})
    submit(store, colleague)  # someone else in the tenant still gets in: 4 of 4
    with pytest.raises(JobRefused, match="tenant_limit"):
        submit(store, colleague)
    for job in kept:
        store.request_cancel(owner(), job.id)


def test_parallel_submits_cannot_slip_past_the_limit(app_engine: Engine, clean: None) -> None:
    store = PostgresJobStore(app_engine, ShiftClock(), JobLimits(per_user=5, per_tenant=50))
    accepted: list[Any] = []
    refused: list[str] = []
    lock = threading.Lock()

    def one() -> None:
        try:
            job = submit(store)
            with lock:
                accepted.append(job)
        except JobRefused as error:
            with lock:
                refused.append(str(error))

    threads = [threading.Thread(target=one) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(accepted) == 5
    assert len(refused) == 15
    for job in accepted:
        store.request_cancel(owner(), job.id)


def test_claiming_is_fair_across_people(app_engine: Engine, clean: None) -> None:
    store = PostgresJobStore(app_engine, ShiftClock())
    flood = [submit(store) for _ in range(5)]
    first = store.claim("worker-f", [CAP], timedelta(seconds=10))
    assert first is not None
    assert first.user_id == "user-analyst-a"
    late = submit(store, owner().model_copy(update={"user_id": "user-employee-a"}))
    second = store.claim("worker-f", [CAP], timedelta(seconds=10))
    assert second is not None
    assert second.id == late.id  # the newcomer goes before the flooder's backlog
    for job in (*flood, late):
        ctx = (
            owner()
            if job.user_id == "user-analyst-a"
            else owner().model_copy(update={"user_id": job.user_id})
        )
        store.request_cancel(ctx, job.id)


class OneAtATime:
    """A memory ledger with room for one job at a time; records the peak."""

    def __init__(self) -> None:
        self.held, self.peak, self.refusals = 0, 0, 0
        self.lock = threading.Lock()

    def reserve(self, kind: str, holder: str, mib: int, ttl: Any) -> Reservation | None:
        with self.lock:
            if self.held >= 1:
                self.refusals += 1
                return None
            self.held += 1
            self.peak = max(self.peak, self.held)
            return Reservation(f"rsv-{holder[-32:]}", kind, holder, mib, datetime.now(UTC))

    def renew(self, *_: Any) -> bool:
        return True

    def release(self, reservation: Reservation, reason: str = "released") -> None:
        with self.lock:
            self.held -= 1


def test_overload_queues_instead_of_overcommitting(app_engine: Engine, clean: None) -> None:
    """G07: two workers, memory for one job: nothing fails, nothing overcommits."""
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock)
    issuer = issuer_for(app_engine, clock)
    ledger = OneAtATime()
    jobs = [submit(store, ms=300) for _ in range(6)]
    workers = [
        Worker(
            store,
            f"worker-o{i}",
            {CAP: mock_long_task},
            issuer=issuer,
            verifier=GrantVerifier({issuer.key_id: issuer.public_key}, clock),
            heartbeat_every=0.05,
            resources=ledger,  # type: ignore[arg-type]
            resource_wait=timedelta(milliseconds=50),
        )
        for i in (1, 2)
    ]
    stop = threading.Event()

    def loop(worker: Worker) -> None:
        while not stop.is_set():
            if worker.run_once() is None:
                time.sleep(0.02)

    threads = [threading.Thread(target=loop, args=(w,)) for w in workers]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + 30
    try:
        while True:
            states = {store.get_for_owner(owner(), j.id).state for j in jobs}  # type: ignore[union-attr]
            if states == {JobState.SUCCEEDED}:
                break
            assert JobState.FAILED not in states
            assert time.monotonic() < deadline, states
            time.sleep(0.1)
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=10)
    assert ledger.peak == 1
    assert ledger.refusals > 0  # the second worker had to wait, and did


def test_a_full_queue_is_refused_over_mcp(live_real: LiveReal, tokens: Tokens, clean: None) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    submitted = []
    for value in range(8):  # the default per-person limit; distinct requests, so no dedupe
        body = live_real.call(token, "submit_mock_task", {"duration_ms": 30000, "value": value})
        submitted.append(body["structuredContent"]["job_id"])
    refused = live_real.call(token, "submit_mock_task", {"duration_ms": 10, "value": 1})
    assert refused["structuredContent"]["code"] == "RESOURCE_QUEUED"
    colleague = tokens.password("pel-test-runner", "employee-a")
    other = live_real.call(colleague, "submit_mock_task", {"duration_ms": 10, "value": 2})
    assert other["structuredContent"]["state"] in {"queued", "running", "succeeded"}
    for job_id in submitted:
        live_real.call(token, "cancel_job", {"job_id": job_id})
