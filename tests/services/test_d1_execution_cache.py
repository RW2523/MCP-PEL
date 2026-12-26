"""D1 execution cache against PostgreSQL (ADR-0041; owner decision 2026-12-26).

Before the cache, every identical request ran again once the first had finished. Now a repeat by
the same person, under the same grant, roles, purpose, policy, models and data, within the
capability's reuse window, gets a new job that is already finished with the earlier result.
Anything else that differs, an expired window, an erased result or an emergency stop means it
runs again.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.jobs import Job, JobState, PostgresJobStore
from pel_core.jobs.cache import ExecutionCache, model_epoch
from pel_core.jobs.pools import JOB_CAPABILITIES, load_pools
from pel_core.schemas import TrustedContext
from pel_core.synthetic import TENANT_A
from tests.services.test_p3_jobs import ShiftClock, clock, ctx

pytestmark = pytest.mark.services
__all__ = ["clock"]
POOLS = load_pools(Path("pools/worker_pools_v1.toml"), JOB_CAPABILITIES)
CAP = "generate_text"
GRANT = "grant-cache-test"


@pytest.fixture(autouse=True)
def _settled(migrator: Engine) -> None:
    settle(migrator)


def settle(migrator: Engine) -> None:
    """Unfinished jobs of these capabilities (left by an earlier step) would be claimed first."""
    with migrator.begin() as db:
        db.execute(text(
            "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, lease_expires_at = NULL "
            "WHERE capability = ANY(:c) AND user_id = ANY(:u) AND state NOT IN "
            "('succeeded', 'failed', 'canceled', 'timed_out')"),
            {"c": [CAP, "ask"], "u": ["user-analyst-a", "user-employee-a"]})  # fmt: skip


@pytest.fixture
def cached(app_engine: Engine, clock: ShiftClock) -> PostgresJobStore:
    return PostgresJobStore(app_engine, clock, pools=POOLS, cache=ExecutionCache(model_epoch()))


def person(**changes: Any) -> TrustedContext:
    base = ctx(**{k: changes.pop(k) for k in ("user", "agent") if k in changes})
    return base.model_copy(update={"grant_id": GRANT, **changes})


def prompt() -> dict[str, Any]:
    return {"prompt": f"synthetic {secrets.token_hex(6)}", "max_tokens": 16}


def run(store: PostgresJobStore, who: TrustedContext, request: dict[str, Any],
        capability: str = CAP) -> Job:  # fmt: skip
    """Submit, then finish it as a worker would (no model is called)."""
    job = store.submit(who, capability, request, side_effect="none")
    assert job.state is JobState.QUEUED
    worker = f"w-{secrets.token_hex(4)}"
    claimed = store.claim(
        worker, [capability], timedelta(seconds=30), pool=POOLS.pool_for(capability)
    )
    assert claimed is not None
    assert claimed.id == job.id
    return store.finish(claimed, worker, JobState.SUCCEEDED,
                        result={"text": "ok", "model": "synthetic", "completion_tokens": 1})  # fmt: skip


def reused_from(migrator: Engine, job_id: str) -> str | None:
    with migrator.connect() as db:
        value = db.execute(text("SELECT reused_from FROM pel.jobs WHERE id = :j"),
                           {"j": job_id}).scalar_one()  # fmt: skip
    return None if value is None else str(value)


def test_the_same_person_reuses_a_recent_identical_result(
    cached: PostgresJobStore, migrator: Engine
) -> None:
    request = prompt()
    first = run(cached, person(), request)
    again = cached.submit(person(), CAP, request, side_effect="none")
    assert again.id != first.id
    assert again.state is JobState.SUCCEEDED
    assert again.result == first.result
    assert again.grant_id == GRANT  # its release is checked against this live grant
    assert reused_from(migrator, again.id) == first.id
    with migrator.connect() as db:
        reasons = db.execute(text("SELECT reason FROM pel.job_events WHERE job_id = :j"),
                             {"j": again.id}).scalars().all()  # fmt: skip
    assert reasons == ["reused"]
    assert cached.get_for_owner(person(user="user-employee-a"), again.id) is None


@pytest.mark.parametrize(
    "other",
    [
        {"grant_id": "grant-cache-other"},
        {"roles": frozenset({"financial_analyst", "employee"})},
        {"purpose": "other_purpose"},
        {"policy_version": "pv-other"},
        {"user": "user-employee-a"},
        {"agent": "agent-cache-test"},
        {"grant_id": None},
    ],
    ids=["grant", "roles", "purpose", "policy", "person", "agent", "no-grant"],
)
def test_anything_else_that_differs_runs_again(
    cached: PostgresJobStore, other: dict[str, Any]
) -> None:
    request = prompt()
    run(cached, person(), request)
    assert cached.submit(person(**other), CAP, request, side_effect="none").state is JobState.QUEUED


def test_a_change_to_the_tenants_data_or_models_runs_again(
    cached: PostgresJobStore, app_engine: Engine, clock: ShiftClock, migrator: Engine
) -> None:
    request = prompt()
    run(cached, person(), request)
    other_models = PostgresJobStore(app_engine, clock, pools=POOLS,
                                    cache=ExecutionCache("other-models"))  # fmt: skip
    assert other_models.submit(person(), CAP, request, side_effect="none").state is JobState.QUEUED
    settle(migrator)
    request = prompt()
    run(cached, person(), request)
    artifact = f"art-{secrets.token_hex(16)}"
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.artifacts (id, tenant_id, user_id, media_type, size_bytes, sha256, "
            "storage_name, label, created_at, expires_at) VALUES (:id, :t, 'user-analyst-a', "
            "'text/plain', 1, :sha, :name, 'L0', now(), now() + interval '1 hour')"),
            {"id": artifact, "t": TENANT_A, "sha": "0" * 64, "name": secrets.token_hex(24)})  # fmt: skip
    try:
        assert cached.submit(person(), CAP, request, side_effect="none").state is JobState.QUEUED
    finally:
        with migrator.begin() as db:
            db.execute(text("DELETE FROM pel.artifacts WHERE id = :id"), {"id": artifact})


def test_an_expired_window_or_an_erased_result_runs_again(
    cached: PostgresJobStore, clock: ShiftClock, migrator: Engine
) -> None:
    request = prompt()
    run(cached, person(), request)
    clock.advance(seconds=POOLS.reuse_seconds(CAP) + 1)
    assert cached.submit(person(), CAP, request, side_effect="none").state is JobState.QUEUED
    settle(migrator)
    request = prompt()
    first = run(cached, person(), request)
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.jobs SET result = NULL, purged_at = now() WHERE id = :j"),
                   {"j": first.id})  # fmt: skip
    assert cached.submit(person(), CAP, request, side_effect="none").state is JobState.QUEUED


def test_nothing_is_reused_during_an_emergency_stop(
    cached: PostgresJobStore, migrator: Engine
) -> None:
    request = prompt()
    run(cached, person(), request)
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.emergency_state SET active = true, since = now(), "
                        "set_by = 'gateway:cache-test'"))  # fmt: skip
    try:
        assert cached.submit(person(), CAP, request, side_effect="none").state is JobState.QUEUED
    finally:
        with migrator.begin() as db:
            db.execute(text("UPDATE pel.emergency_state SET active = false, lifted_at = now(), "
                            "lifted_by = 'pelctl:cache-test'"))  # fmt: skip


def test_only_reviewed_capabilities_without_side_effects_are_reused(
    cached: PostgresJobStore,
) -> None:
    assert POOLS.reuse_seconds("ask") == 0  # the planner always plans again
    request = {"question": f"synthetic {secrets.token_hex(6)}"}
    run(cached, person(), request, capability="ask")
    assert cached.submit(person(), "ask", request, side_effect="none").state is JobState.QUEUED
    request = prompt()
    run(cached, person(), request)
    effect = cached.submit(person(), CAP, request, side_effect="private_write")
    assert effect.state is JobState.QUEUED


def test_an_idempotency_key_still_returns_its_own_job(cached: PostgresJobStore) -> None:
    request = prompt()
    first = run(cached, person(), request)
    key = f"k-{secrets.token_hex(8)}"
    keyed = cached.submit(person(), CAP, request, side_effect="none", idempotency_key=key)
    assert keyed.state is JobState.SUCCEEDED  # a new key: reused from the first
    assert cached.submit(person(), CAP, request, side_effect="none",
                         idempotency_key=key).id == keyed.id  # fmt: skip
    assert keyed.id != first.id


def test_without_the_cache_nothing_is_reused(app_engine: Engine, clock: ShiftClock) -> None:
    plain = PostgresJobStore(app_engine, clock, pools=POOLS)
    request = prompt()
    run(plain, person(), request)
    assert plain.submit(person(), CAP, request, side_effect="none").state is JobState.QUEUED
