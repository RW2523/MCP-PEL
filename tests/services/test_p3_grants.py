"""P3.3 execution grants against the real registry and Cedar policy. Mock capability only."""

from __future__ import annotations

import json
import secrets
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.gateway.job_tools import JOB_POLICY_NAMES
from pel_core.identity.registry import RegistryIdentityResolver
from pel_core.jobs import (
    GrantIssuer,
    GrantVerifier,
    Job,
    JobState,
    PostgresJobStore,
    Worker,
    mock_long_task,
)
from pel_core.policy import CedarPolicyEngine, PolicySet, load_policy_set
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.synthetic import TENANT_A
from tests.conftest import POLICY_DIR
from tests.services.conftest import new_grant

pytestmark = pytest.mark.services
CAP = "mock_long_task"
LEASE = timedelta(seconds=10)


class ShiftClock:
    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset

    def advance(self, **delta: float) -> None:
        self.offset += timedelta(**delta)


def owner(grant_id: str | None = None) -> TrustedContext:
    now = datetime.now(UTC)
    extra: dict[str, Any] = (
        {"grant_id": grant_id, "purpose": "financial_reporting"} if grant_id else {}
    )
    return TrustedContext(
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
        **extra,
    )


@pytest.fixture
def clock() -> ShiftClock:
    return ShiftClock()


@pytest.fixture
def store(app_engine: Engine, clock: ShiftClock, migrator: Engine) -> PostgresJobStore:
    with migrator.begin() as db:
        db.execute(
            text(
                "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, "
                "lease_expires_at = NULL WHERE capability = :c AND state NOT IN "
                "('succeeded', 'failed', 'canceled', 'timed_out')"
            ),
            {"c": CAP},
        )
    return PostgresJobStore(app_engine, clock)


def issuer_for(
    app_engine: Engine, clock: ShiftClock, policies: PolicySet | None = None
) -> GrantIssuer:
    return GrantIssuer(
        owners=RegistryIdentityResolver(app_engine, clock, lambda: "pv-test"),
        policy=CedarPolicyEngine(policies or load_policy_set(POLICY_DIR), clock=clock),
        clock=clock,
        policy_names=JOB_POLICY_NAMES,
    )


def claimed(store: PostgresJobStore, ctx: TrustedContext | None = None) -> Job:
    store.submit(
        ctx or owner(),
        CAP,
        {"duration_ms": 20, "value": secrets.randbelow(10**6)},
        side_effect="none",
        idempotency_key=f"g-{secrets.token_hex(8)}",
    )
    job = store.claim("worker-1", [CAP], LEASE)
    assert job is not None
    return job


# --- the grant itself ------------------------------------------------------------------


def test_a_valid_attempt_gets_a_verifiable_grant_bound_to_it(
    store: PostgresJobStore, app_engine: Engine, clock: ShiftClock
) -> None:
    issuer = issuer_for(app_engine, clock)
    verifier = GrantVerifier({issuer.key_id: issuer.public_key}, clock)
    job = claimed(store)
    grant = issuer.issue(job, LEASE)
    assert grant is not None
    assert verifier.verify(grant, job)
    body = json.loads(grant.body_canonical)
    assert (body["job_id"], body["attempt"], body["capability"], body["request_digest"]) == (
        job.id,
        1,
        CAP,
        job.request_digest,
    )
    assert body["policy_id"] == "mock_jobs_v1"
    assert "token" not in grant.body_canonical.lower()


def test_tampered_foreign_mismatched_and_expired_grants_are_refused(
    store: PostgresJobStore, app_engine: Engine, clock: ShiftClock
) -> None:
    issuer = issuer_for(app_engine, clock)
    verifier = GrantVerifier({issuer.key_id: issuer.public_key}, clock)
    job = claimed(store)
    grant = issuer.issue(job, LEASE)
    assert grant is not None
    body = json.loads(grant.body_canonical)
    forged = json.dumps({**body, "attempt": 2}, sort_keys=True, separators=(",", ":"))
    other_issuer = issuer_for(app_engine, clock)
    foreign = other_issuer.issue(job, LEASE)
    other_job = claimed(store)
    cases = {
        "nothing": None,
        "changed body": replace(grant, body_canonical=forged),
        "changed signature": replace(
            grant, signature=("A" if grant.signature[0] != "A" else "B") + grant.signature[1:]
        ),
        "unknown key": foreign,
    }
    for label, candidate in cases.items():
        assert not verifier.verify(candidate, job), label
    assert not verifier.verify(grant, other_job)
    assert not verifier.verify(grant, replace(job, attempts=2))
    assert not verifier.verify(grant, replace(job, request_digest="0" * 64))
    assert not verifier.verify(grant, replace(job, user_id="user-employee-a"))
    clock.advance(seconds=11)
    assert not verifier.verify(grant, job)


def test_an_unmapped_capability_gets_no_grant(
    store: PostgresJobStore, app_engine: Engine, clock: ShiftClock
) -> None:
    job = claimed(store)
    assert issuer_for(app_engine, clock).issue(replace(job, capability="shell"), LEASE) is None


# --- reauthorization at execution time ----------------------------------------------------


def _run(
    store: PostgresJobStore, issuer: GrantIssuer, clock: ShiftClock
) -> tuple[Job | None, list[str]]:
    calls: list[str] = []

    def handler(job: Job, should_cancel: Any) -> Mapping[str, Any]:
        calls.append(job.id)
        return mock_long_task(job, should_cancel)

    worker = Worker(
        store,
        "worker-g",
        {CAP: handler},
        issuer=issuer,
        verifier=GrantVerifier({issuer.key_id: issuer.public_key}, clock),
        heartbeat_every=0.05,
    )
    return worker.run_once(), calls


@pytest.mark.parametrize(
    ("change", "undo"),
    [
        (
            "UPDATE pel.users SET active = false WHERE id = 'user-analyst-a'",
            "UPDATE pel.users SET active = true WHERE id = 'user-analyst-a'",
        ),
        (
            "UPDATE pel.clients SET revoked_at = now() WHERE client_id = 'pel-test-runner'",
            "UPDATE pel.clients SET revoked_at = NULL WHERE client_id = 'pel-test-runner'",
        ),
        (
            "UPDATE pel.clients SET enrolled = false WHERE client_id = 'pel-test-runner'",
            "UPDATE pel.clients SET enrolled = true WHERE client_id = 'pel-test-runner'",
        ),
        (
            "DELETE FROM pel.user_roles WHERE user_id = 'user-analyst-a' AND role = 'financial_analyst'",
            "INSERT INTO pel.user_roles VALUES ('user-analyst-a', 'financial_analyst') ON CONFLICT DO NOTHING",
        ),
    ],
)
def test_a_change_after_submission_stops_execution(
    store: PostgresJobStore,
    app_engine: Engine,
    clock: ShiftClock,
    migrator: Engine,
    change: str,
    undo: str,
) -> None:
    job = store.submit(
        owner(),
        CAP,
        {"duration_ms": 20, "value": secrets.randbelow(10**6)},
        side_effect="none",
        idempotency_key=f"g-{secrets.token_hex(8)}",
    )
    with migrator.begin() as db:
        db.execute(text(change))
    try:
        done, calls = _run(store, issuer_for(app_engine, clock), clock)
    finally:
        with migrator.begin() as db:
            db.execute(text(undo))
    assert done is not None
    assert done.id == job.id
    assert (done.state, done.error_code) == (JobState.FAILED, "not_authorized")
    assert calls == []  # the handler never ran


def test_a_revoked_grant_stops_execution_and_is_never_swapped(
    store: PostgresJobStore, app_engine: Engine, clock: ShiftClock, migrator: Engine
) -> None:
    from pel_core.cli import revoke_grant

    grant_id = new_grant(migrator, "user-analyst-a")
    job = store.submit(
        owner(grant_id),
        CAP,
        {"duration_ms": 20, "value": secrets.randbelow(10**6)},
        side_effect="none",
        idempotency_key=f"g-{secrets.token_hex(8)}",
    )
    assert revoke_grant(migrator, grant_id)
    new_grant(migrator, "user-analyst-a")  # a newer grant exists, but it is not the job's grant
    done, calls = _run(store, issuer_for(app_engine, clock), clock)
    assert done is not None
    assert (done.id, done.state, done.error_code) == (job.id, JobState.FAILED, "not_authorized")
    assert calls == []


def test_a_policy_change_stops_execution(
    store: PostgresJobStore, app_engine: Engine, clock: ShiftClock
) -> None:
    store.submit(
        owner(),
        CAP,
        {"duration_ms": 20, "value": secrets.randbelow(10**6)},
        side_effect="none",
        idempotency_key=f"g-{secrets.token_hex(8)}",
    )
    full = load_policy_set(POLICY_DIR)
    without_jobs = PolicySet(tuple(d for d in full.documents if d.id != "mock_jobs_v1"))
    done, calls = _run(store, issuer_for(app_engine, clock, without_jobs), clock)
    assert done is not None
    assert (done.state, done.error_code) == (JobState.FAILED, "not_authorized")
    assert calls == []


def test_every_retry_is_reauthorized_with_a_fresh_grant(
    store: PostgresJobStore, app_engine: Engine, clock: ShiftClock
) -> None:
    issuer = issuer_for(app_engine, clock)
    verifier = GrantVerifier({issuer.key_id: issuer.public_key}, clock)
    first = claimed(store)
    first_grant = issuer.issue(first, LEASE)
    assert verifier.verify(first_grant, first)
    clock.advance(seconds=11)
    store.reconcile()
    clock.advance(seconds=2)
    second = store.claim("worker-2", [CAP], LEASE)
    assert second is not None
    assert (second.id, second.attempts) == (first.id, 2)
    assert not verifier.verify(first_grant, second)
    assert verifier.verify(issuer.issue(second, LEASE), second)


def test_the_happy_path_still_runs(
    store: PostgresJobStore, app_engine: Engine, clock: ShiftClock
) -> None:
    store.submit(
        owner(),
        CAP,
        {"duration_ms": 20, "value": 77},
        side_effect="none",
        idempotency_key=f"g-{secrets.token_hex(8)}",
    )
    done, calls = _run(store, issuer_for(app_engine, clock), clock)
    assert done is not None
    assert (done.state, done.result) == (JobState.SUCCEEDED, {"value": 77})
    assert calls == [done.id]


def test_a_reauthorization_that_errors_mid_job_stops_it(
    store: PostgresJobStore, app_engine: Engine, clock: ShiftClock
) -> None:
    """Audit fix: the in-flight re-check fails closed. An error while re-checking (here, the
    registry becomes unreachable) ends the job as not_authorized and discards any result."""
    real = issuer_for(app_engine, clock)

    class BreaksAfterTheFirstGrant:
        key_id = real.key_id
        public_key = real.public_key
        issued = 0

        def issue(self, job: Job, lease: timedelta) -> Any:
            self.issued += 1
            if self.issued > 1:
                raise RuntimeError("registry unavailable")
            return real.issue(job, lease)

    store.submit(
        owner(),
        CAP,
        {"duration_ms": 3000, "value": 13},
        side_effect="none",
        idempotency_key=f"g-{secrets.token_hex(8)}",
    )
    issuer = BreaksAfterTheFirstGrant()
    worker = Worker(
        store,
        "worker-g",
        {CAP: mock_long_task},
        issuer=issuer,  # type: ignore[arg-type]
        verifier=GrantVerifier({real.key_id: real.public_key}, clock),
        heartbeat_every=0.05,
        reauthorize_every=0.2,
    )
    done = worker.run_once()
    assert done is not None
    assert (done.state, done.error_code, done.result) == (
        JobState.FAILED,
        "not_authorized",
        None,
    )
    assert issuer.issued >= 2
