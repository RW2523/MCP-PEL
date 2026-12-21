"""P3.6 resource reservations against the real PostgreSQL (mock numbers)."""

from __future__ import annotations

import secrets
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, exc, text

from pel_core.adapters import AppState, LifecycleManager, NotReady
from pel_core.adapters.mock import MockAdapter
from pel_core.gateway.job_tools import JOB_POLICY_NAMES
from pel_core.identity.registry import RegistryIdentityResolver
from pel_core.jobs import (
    GrantIssuer,
    GrantVerifier,
    JobState,
    PostgresJobStore,
    Worker,
    mock_long_task,
)
from pel_core.policy import CedarPolicyEngine, load_policy_set
from pel_core.resources import ResourceLedger
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.synthetic import TENANT_A
from tests.conftest import POLICY_DIR

pytestmark = pytest.mark.services
GIB = 1024


class ShiftClock:
    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset

    def advance(self, **delta: float) -> None:
        self.offset += timedelta(**delta)


@pytest.fixture
def clock() -> ShiftClock:
    return ShiftClock()


@pytest.fixture(autouse=True)
def _empty_ledger(migrator: Engine) -> None:
    """Each test starts with no active reservations (the ledger is global by design)."""
    with migrator.begin() as db:
        db.execute(
            text(
                "UPDATE pel.reservations SET released_at = now(), released_reason = 'test_reset' "
                "WHERE released_at IS NULL"
            )
        )
        db.execute(
            text(
                "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, lease_expires_at = NULL "
                "WHERE capability = 'mock_long_task' AND state NOT IN "
                "('succeeded', 'failed', 'canceled', 'timed_out')"
            )
        )


def ledger(
    app_engine: Engine,
    clock: ShiftClock,
    capacity_gib: int = 20,
    available_gib: int = 100,
    headroom_gib: int = 4,
) -> ResourceLedger:
    return ResourceLedger(
        app_engine,
        clock,
        capacity_mib=capacity_gib * GIB,
        headroom_mib=headroom_gib * GIB,
        available_mib=lambda: available_gib * GIB,
    )


def test_over_commit_is_refused(app_engine: Engine, clock: ShiftClock) -> None:
    book = ledger(app_engine, clock)  # 20 GiB total, 4 GiB headroom: 16 GiB to give
    a = book.reserve("app", "a", 10 * GIB, timedelta(minutes=5))
    assert a is not None
    assert book.reserve("app", "b", 7 * GIB, timedelta(minutes=5)) is None
    b = book.reserve("app", "b", 6 * GIB, timedelta(minutes=5))
    assert b is not None
    assert book.used_mib() == 16 * GIB
    book.release(a)
    book.release(a)  # idempotent
    assert book.used_mib() == 6 * GIB


def test_concurrent_reservations_never_over_commit(app_engine: Engine, clock: ShiftClock) -> None:
    book = ledger(app_engine, clock)
    granted: list[Any] = []
    lock = threading.Lock()

    def ask(n: int) -> None:
        r = book.reserve("job", f"job-{n}", 3 * GIB, timedelta(minutes=5))
        with lock:
            granted.append(r)

    threads = [threading.Thread(target=ask, args=(n,)) for n in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sum(r is not None for r in granted) == 5  # 5 x 3 GiB fit in 16 GiB; a sixth does not
    assert book.used_mib() == 15 * GIB


def test_a_crashed_holder_is_reclaimed_by_expiry(app_engine: Engine, clock: ShiftClock) -> None:
    book = ledger(app_engine, clock)
    held = book.reserve("job", "job-crashed", 16 * GIB, timedelta(seconds=30))
    assert held is not None
    assert book.reserve("job", "job-next", GIB, timedelta(seconds=30)) is None
    clock.advance(seconds=31)
    assert book.reserve("job", "job-next", GIB, timedelta(seconds=30)) is not None
    assert not book.renew(held, timedelta(minutes=1))  # an expired reservation cannot come back


def test_renewal_keeps_a_live_holder(app_engine: Engine, clock: ShiftClock) -> None:
    book = ledger(app_engine, clock)
    held = book.reserve("app", "busy", 16 * GIB, timedelta(seconds=30))
    assert held is not None
    for _ in range(3):
        clock.advance(seconds=20)
        assert book.renew(held, timedelta(seconds=30))
    assert book.reserve("app", "other", GIB, timedelta(seconds=30)) is None


def test_memory_used_outside_mcp_pel_is_respected(app_engine: Engine, clock: ShiftClock) -> None:
    """Accounting says yes, but the operating system has little free memory: refuse."""
    book = ledger(app_engine, clock, capacity_gib=120, available_gib=10, headroom_gib=4)
    assert book.reserve("app", "big", 8 * GIB, timedelta(minutes=5)) is None
    assert book.reserve("app", "small", 5 * GIB, timedelta(minutes=5)) is not None


def test_the_lifecycle_reserves_before_starting(app_engine: Engine, clock: ShiftClock) -> None:
    from pel_core.adapters.contracts import AdapterManifest
    from pel_core.adapters.manifests import load_manifest
    from pel_core.adapters.mock import MANIFEST

    base = load_manifest(MANIFEST).model_dump()
    heavy = AdapterManifest.model_validate(
        {**base, "resources": {"memory_gib": 12, "peak_memory_gib": 12, "measured": False}}
    )
    book = ledger(app_engine, clock)
    adapter = MockAdapter(manifest=heavy)
    lifecycle = LifecycleManager({"mock-app": adapter}, clock, resources=book)
    lease = lifecycle.ensure_ready("mock-app", "job-1")
    assert book.used_mib() == 12 * GIB
    blocker = book.reserve("job", "other", 4 * GIB, timedelta(minutes=5))
    assert blocker is not None
    lifecycle.release(lease)
    clock.advance(seconds=61)
    assert lifecycle.reap_idle() == ["mock-app"]
    assert book.used_mib() == 4 * GIB  # the app's reservation went with it
    book.reserve("job", "filler", 9 * GIB, timedelta(minutes=5))
    with pytest.raises(NotReady, match="insufficient_resources"):
        lifecycle.ensure_ready("mock-app", "job-2")
    assert adapter.start_calls == 1  # it was not started without memory
    assert lifecycle.state("mock-app") is AppState.STOPPED


def test_a_job_waits_for_memory_without_spending_an_attempt(
    app_engine: Engine, clock: ShiftClock
) -> None:
    now = datetime.now(UTC)
    owner = TrustedContext(
        user_id="user-analyst-a",
        tenant_id=TENANT_A,
        roles=frozenset({"financial_analyst"}),
        client_id="pel-test-runner",
        device_id="device-test-runner",
        device_enrolled=True,
        session_id="sess-test",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(hours=2),
        policy_version="pv-test",
    )
    store = PostgresJobStore(app_engine, clock)
    job = store.submit(
        owner,
        "mock_long_task",
        {"duration_ms": 20, "value": 5},
        side_effect="none",
        idempotency_key=f"r-{secrets.token_hex(8)}",
    )
    book = ledger(app_engine, clock)
    hog = book.reserve("app", "hog", 16 * GIB, timedelta(minutes=5))
    assert hog is not None
    issuer = GrantIssuer(
        owners=RegistryIdentityResolver(app_engine, clock, lambda: "pv"),
        policy=CedarPolicyEngine(load_policy_set(POLICY_DIR), clock=clock),
        clock=clock,
        policy_names=JOB_POLICY_NAMES,
    )
    worker = Worker(
        store,
        "worker-r",
        {"mock_long_task": mock_long_task},
        issuer=issuer,
        verifier=GrantVerifier({issuer.key_id: issuer.public_key}, clock),
        heartbeat_every=0.05,
        resources=book,
    )
    deferred = worker.run_once()
    assert deferred is not None
    assert (deferred.id, deferred.state, deferred.real_attempts) == (job.id, JobState.RETRY_WAIT, 0)
    assert deferred.attempts == 1  # the fencing token is spent, never reused (R02)
    assert ("running", "retry_wait", "waiting_for_resources") in store.events(job.id)
    book.release(hog)
    clock.advance(seconds=6)
    done = worker.run_once()
    assert done is not None
    assert (done.state, done.real_attempts, done.result) == (JobState.SUCCEEDED, 1, {"value": 5})
    assert book.used_mib() == 0  # the job's reservation was released after it ran


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM pel.reservations",
        "UPDATE pel.reservations SET memory_mib = 1",
        "UPDATE pel.reservations SET holder_id = 'someone-else'",
    ],
)
def test_the_gateway_role_cannot_rewrite_reservations(app_engine: Engine, statement: str) -> None:
    with pytest.raises(exc.ProgrammingError), app_engine.begin() as db:
        db.execute(text(statement))
