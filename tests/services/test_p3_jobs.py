"""P3.1 durable jobs against the real PostgreSQL. Mock capability only; no data, no network."""

from __future__ import annotations

import secrets
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, exc, text

from pel_core.gateway.job_tools import JOB_POLICY_NAMES
from pel_core.identity.registry import RegistryIdentityResolver
from pel_core.jobs import (
    Canceled,
    GrantIssuer,
    GrantVerifier,
    IllegalTransition,
    Job,
    JobConflict,
    JobState,
    PostgresJobStore,
    StaleLease,
    Worker,
    check_transition,
    mock_long_task,
)
from pel_core.policy import CedarPolicyEngine, load_policy_set
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.synthetic import TENANT_A, TENANT_B
from tests.conftest import POLICY_DIR

pytestmark = pytest.mark.services
CAP = "mock_long_task"


class ShiftClock:
    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset

    def advance(self, **delta: float) -> None:
        self.offset += timedelta(**delta)


def ctx(
    user: str = "user-analyst-a", tenant: str = TENANT_A, agent: str | None = None
) -> TrustedContext:
    now = datetime.now(UTC)
    extra: dict[str, Any] = {}
    if agent:
        extra = {"agent_id": agent, "delegation_parent": "user-employee-a"}
    return TrustedContext(
        user_id=user,
        tenant_id=tenant,
        roles=frozenset({"financial_analyst"}),
        client_id="pel-test-runner",
        device_id="device-test-runner",
        device_enrolled=True,
        session_id="sess-test",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(hours=2),
        policy_version="pv-test",
        **extra,
    )


@pytest.fixture
def clock() -> ShiftClock:
    return ShiftClock()


@pytest.fixture
def store(app_engine: Engine, clock: ShiftClock) -> PostgresJobStore:
    return PostgresJobStore(app_engine, clock)


@pytest.fixture(autouse=True)
def _quiet_queue(migrator: Engine) -> None:
    """Earlier runs may leave queued mock jobs; settle them so each test sees only its own."""
    with migrator.begin() as db:
        db.execute(
            text(
                "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, "
                "lease_expires_at = NULL WHERE capability = :c AND state NOT IN "
                "('succeeded', 'failed', 'canceled', 'timed_out')"
            ),
            {"c": CAP},
        )


_KIT: dict[str, Any] = {}


@pytest.fixture(autouse=True)
def _grants(app_engine: Engine, clock: ShiftClock) -> None:
    """A real grant issuer for every worker in this module: registry identity plus Cedar policy,
    on the same shifted clock as the store."""
    owners = RegistryIdentityResolver(app_engine, clock, lambda: "pv-test")
    issuer = GrantIssuer(
        owners=owners,
        policy=CedarPolicyEngine(load_policy_set(POLICY_DIR), clock=clock),
        clock=clock,
        policy_names=JOB_POLICY_NAMES,
    )
    _KIT["issuer"] = issuer
    _KIT["verifier"] = GrantVerifier({issuer.key_id: issuer.public_key}, clock)


def make_worker(store: PostgresJobStore, name: str, handlers: dict[str, Any]) -> Worker:
    return Worker(
        store,
        name,
        handlers,
        issuer=_KIT["issuer"],
        verifier=_KIT["verifier"],
        heartbeat_every=0.05,
    )


def key() -> str:
    return f"test-{secrets.token_hex(8)}"


def submit(store: PostgresJobStore, **kwargs: Any) -> Job:
    arguments = kwargs.pop("arguments", {"duration_ms": 50, "value": 7})
    return store.submit(
        ctx(),
        CAP,
        arguments,
        side_effect=kwargs.pop("side_effect", "none"),
        idempotency_key=kwargs.pop("idempotency_key", key()),
        **kwargs,
    )


# --- submission and ownership ------------------------------------------------------


def test_duplicate_submit_returns_the_same_job(store: PostgresJobStore) -> None:
    k = key()
    first = submit(store, idempotency_key=k)
    again = submit(store, idempotency_key=k)
    assert first.id == again.id
    assert first.state is JobState.QUEUED
    with pytest.raises(JobConflict):
        submit(store, idempotency_key=k, arguments={"duration_ms": 50, "value": 8})


def test_without_a_key_only_unfinished_identical_jobs_are_reused(store: PostgresJobStore) -> None:
    arguments = {"duration_ms": 50, "value": secrets.randbelow(10**6)}
    a = store.submit(ctx(), CAP, arguments, side_effect="none")
    b = store.submit(ctx(), CAP, arguments, side_effect="none")
    assert a.id == b.id  # a client retry while the job is queued
    running = store.claim("worker-1", [CAP], timedelta(seconds=5))
    assert running is not None
    store.finish(running, "worker-1", JobState.SUCCEEDED, result={"value": 1})
    c = store.submit(ctx(), CAP, arguments, side_effect="none")
    assert c.id != a.id  # a repeat after completion is a new job
    assert store.submit(ctx("user-employee-a"), CAP, arguments, side_effect="none").id != c.id


def test_concurrent_identical_keyless_submits_make_one_job(store: PostgresJobStore) -> None:
    arguments = {"duration_ms": 50, "value": secrets.randbelow(10**6)}
    ids: list[str] = []
    lock = threading.Lock()

    def go() -> None:
        job = store.submit(ctx(), CAP, arguments, side_effect="none")
        with lock:
            ids.append(job.id)

    threads = [threading.Thread(target=go) for _ in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert len(ids) == 10
    assert len(set(ids)) == 1


def test_another_principal_cannot_see_or_cancel_a_job(store: PostgresJobStore) -> None:
    job = submit(store)
    for other in (
        ctx("user-employee-a"),
        ctx("user-analyst-b", TENANT_B),
        ctx(agent="agent-ext-1"),
    ):
        assert store.get_for_owner(other, job.id) is None
        assert store.request_cancel(other, job.id) is None
    assert store.get_for_owner(ctx(), "job-" + "0" * 32) is None
    assert store.get_for_owner(ctx(), job.id) is not None


def test_jobs_with_side_effects_get_one_attempt(store: PostgresJobStore) -> None:
    assert submit(store, side_effect="external_effect", max_attempts=5).max_attempts == 1
    assert submit(store, side_effect="none", max_attempts=5).max_attempts == 5


# --- workers ------------------------------------------------------------------------


def test_a_worker_runs_a_job_to_success_with_an_outbox_trail(store: PostgresJobStore) -> None:
    job = submit(store)
    done = make_worker(store, "worker-1", {CAP: mock_long_task}).run_once()
    assert done is not None
    assert (done.id, done.state, done.result, done.attempts) == (
        job.id,
        JobState.SUCCEEDED,
        {"value": 7},
        1,
    )
    assert store.events(job.id) == [
        (None, "queued", "submitted"),
        ("queued", "running", "claimed"),
        ("running", "succeeded", "succeeded"),
    ]


def test_two_workers_never_run_the_same_job(store: PostgresJobStore) -> None:
    ids = {submit(store, arguments={"duration_ms": 30, "value": i}).id for i in range(10)}
    ran: list[str] = []
    lock = threading.Lock()

    def work(name: str) -> None:
        worker = make_worker(store, name, {CAP: mock_long_task})
        while (job := worker.run_once()) is not None:
            with lock:
                ran.append(job.id)

    threads = [threading.Thread(target=work, args=(f"worker-{n}",)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert sorted(ran) == sorted(ids)  # every job exactly once


def test_a_lost_worker_is_fenced_and_its_job_recovered(
    store: PostgresJobStore, clock: ShiftClock
) -> None:
    job = submit(store)
    stale = store.claim("worker-lost", [CAP], timedelta(seconds=5))
    assert stale is not None
    clock.advance(seconds=6)
    with pytest.raises(StaleLease):
        store.heartbeat(stale, "worker-lost", timedelta(seconds=5))
    assert store.reconcile() >= 1
    waiting = store.get_for_owner(ctx(), job.id)
    assert waiting is not None
    assert waiting.state is JobState.RETRY_WAIT
    assert store.claim("worker-new", [CAP], timedelta(seconds=5)) is None  # back-off not over
    clock.advance(seconds=2)
    fresh = store.claim("worker-new", [CAP], timedelta(seconds=5))
    assert fresh is not None
    assert (fresh.id, fresh.attempts) == (job.id, 2)
    with pytest.raises(StaleLease):  # the old worker wakes up and tries to report
        store.finish(stale, "worker-lost", JobState.SUCCEEDED, result={"value": 1})
    done = store.finish(fresh, "worker-new", JobState.SUCCEEDED, result={"value": 7})
    assert done.state is JobState.SUCCEEDED


def test_a_lost_job_with_side_effects_is_failed_not_retried(
    store: PostgresJobStore, clock: ShiftClock
) -> None:
    job = submit(store, side_effect="external_effect")
    assert store.claim("worker-lost", [CAP], timedelta(seconds=5)) is not None
    clock.advance(seconds=6)
    store.reconcile()
    lost = store.get_for_owner(ctx(), job.id)
    assert lost is not None
    assert (lost.state, lost.error_code) == (JobState.FAILED, "worker_lost")


def test_retries_stop_at_max_attempts(store: PostgresJobStore, clock: ShiftClock) -> None:
    job = submit(store, max_attempts=2)
    for _ in range(2):
        clock.advance(minutes=1)
        assert store.claim("worker-flaky", [CAP], timedelta(seconds=5)) is not None
        clock.advance(seconds=6)
        store.reconcile()
    final = store.get_for_owner(ctx(), job.id)
    assert final is not None
    assert (final.state, final.attempts, final.error_code) == (JobState.FAILED, 2, "worker_lost")


def test_deadlines_time_jobs_out(store: PostgresJobStore, clock: ShiftClock) -> None:
    queued = submit(store, timeout=timedelta(seconds=30))
    clock.advance(seconds=31)
    assert store.claim("worker-1", [CAP], timedelta(seconds=5)) is None
    store.reconcile()
    timed_out = store.get_for_owner(ctx(), queued.id)
    assert timed_out is not None
    assert timed_out.state is JobState.TIMED_OUT


# --- cancellation --------------------------------------------------------------------


def test_cancel_before_start(store: PostgresJobStore) -> None:
    job = submit(store)
    canceled = store.request_cancel(ctx(), job.id)
    assert canceled is not None
    assert canceled.state is JobState.CANCELED
    assert store.claim("worker-1", [CAP], timedelta(seconds=5)) is None


def test_cancel_while_running_stops_the_worker(store: PostgresJobStore) -> None:
    job = submit(store, arguments={"duration_ms": 5000, "value": 1})
    worker = make_worker(store, "worker-1", {CAP: mock_long_task})
    outcome: list[Job | None] = []
    thread = threading.Thread(target=lambda: outcome.append(worker.run_once()))
    thread.start()
    deadline = time.monotonic() + 10
    while (
        current := store.get_for_owner(ctx(), job.id)
    ) is not None and current.state is not JobState.RUNNING:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    started = time.monotonic()
    requested = store.request_cancel(ctx(), job.id)
    assert requested is not None
    assert requested.state is JobState.CANCEL_REQUESTED
    thread.join(timeout=10)
    assert time.monotonic() - started < 2  # far less than the 5 s the task would take
    assert outcome[0] is not None
    assert outcome[0].state is JobState.CANCELED
    assert [e[1] for e in store.events(job.id)] == [
        "queued",
        "running",
        "cancel_requested",
        "canceled",
    ]


# --- integrity ------------------------------------------------------------------------


def test_finished_jobs_cannot_be_moved_again(store: PostgresJobStore) -> None:
    job = submit(store)
    running = store.claim("worker-1", [CAP], timedelta(seconds=5))
    assert running is not None
    done = store.finish(running, "worker-1", JobState.SUCCEEDED, result={"value": 7})
    with pytest.raises(StaleLease):
        store.finish(running, "worker-1", JobState.FAILED)
    assert store.request_cancel(ctx(), job.id) == store.get_for_owner(ctx(), job.id)
    assert done.state is JobState.SUCCEEDED
    with pytest.raises(ValueError, match="only report"):
        store.finish(running, "worker-1", JobState.QUEUED)
    with pytest.raises(IllegalTransition):
        check_transition(JobState.SUCCEEDED, JobState.RUNNING)


def test_a_handler_error_records_only_its_type(store: PostgresJobStore) -> None:
    job = submit(store)

    def leaky(job: Job, should_cancel: Any) -> dict[str, int]:
        raise RuntimeError("PELCANARY-EMP-0001 salary 123456")

    done = make_worker(store, "worker-1", {CAP: leaky}).run_once()
    assert done is not None
    assert (done.state, done.error_code) == (JobState.FAILED, "RuntimeError")
    with store._engine.connect() as db:
        row = db.execute(
            text("SELECT row_to_json(j)::text FROM pel.jobs j WHERE id = :i"), {"i": job.id}
        ).scalar_one()
    assert "PELCANARY" not in row
    assert "123456" not in row


def test_a_handler_that_stops_unasked_has_failed(store: PostgresJobStore) -> None:
    submit(store)

    def stops(job: Job, should_cancel: Any) -> dict[str, int]:
        raise Canceled

    done = make_worker(store, "worker-1", {CAP: stops}).run_once()
    assert done is not None
    assert (done.state, done.error_code) == (JobState.FAILED, "stopped_without_request")


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM pel.jobs",
        "DELETE FROM pel.job_events",
        "UPDATE pel.job_events SET reason = 'x'",
        "TRUNCATE pel.jobs",
    ],
)
def test_the_gateway_role_cannot_erase_job_history(app_engine: Engine, statement: str) -> None:
    with pytest.raises(exc.ProgrammingError), app_engine.begin() as db:
        db.execute(text(statement))


def test_the_database_refuses_a_running_job_without_a_lease(
    migrator: Engine, store: PostgresJobStore
) -> None:
    job = submit(store)
    with pytest.raises(exc.IntegrityError), migrator.begin() as db:
        db.execute(text("UPDATE pel.jobs SET state = 'running' WHERE id = :i"), {"i": job.id})


def test_reconcile_never_retries_side_effects_even_if_attempts_remain(
    store: PostgresJobStore, clock: ShiftClock, migrator: Engine
) -> None:
    """Second layer: submit already gives side-effect jobs one attempt; reconcile must refuse to
    retry them anyway, in case a row was created some other way."""
    job = submit(store, side_effect="external_effect")
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.jobs SET max_attempts = 3 WHERE id = :i"), {"i": job.id})
    assert store.claim("worker-lost", [CAP], timedelta(seconds=5)) is not None
    clock.advance(seconds=6)
    store.reconcile()
    lost = store.get_for_owner(ctx(), job.id)
    assert lost is not None
    assert (lost.state, lost.error_code) == (JobState.FAILED, "worker_lost")
