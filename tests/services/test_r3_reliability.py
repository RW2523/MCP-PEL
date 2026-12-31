"""Remediation of 2026-12-31, reliability findings against PostgreSQL and a running gateway. Each
fails on the code at bd6dcab.

A1 an approved action whose job died before it began could never be run;
A2 repeating a workflow with a standing approval while it ran was an internal error, and two
   callers at once could cancel each other's run;
C1 a reused result kept itself fresh for ever.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from pel_core import emergency
from pel_core.approvals import ApprovalStore
from pel_core.cli import decide_approval
from pel_core.clock import utc_now
from pel_core.jobs import JobState, PostgresJobStore
from pel_core.jobs.pools import JOB_CAPABILITIES, load_pools
from pel_core.private_api.config import canonical
from pel_core.schemas import TrustedContext
from tests.apitools import Shop, running_shop
from tests.services.conftest import LiveReal, Tokens
from tests.services.test_d1_execution_cache import cached, person, prompt, run
from tests.services.test_f1_emergency_stop import state, wait_for
from tests.services.test_p3_jobs import ShiftClock, clock, ctx
from tests.services.test_private_apis import ask, live

pytestmark = pytest.mark.services
__all__ = ["cached", "clock", "live"]
POOLS = load_pools(Path("pools/worker_pools_v1.toml"), JOB_CAPABILITIES)


@pytest.fixture
def shop() -> Iterator[Shop]:
    with running_shop() as running:
        yield running


# --- A1 ----------------------------------------------------------------------------------------


def test_an_approved_action_whose_job_never_began_can_still_run_once(
    live: LiveReal, tokens: Tokens, shop: Shop, migrator: Engine
) -> None:
    """The first job was stopped (or its worker lost) before it bound the approval to itself."""
    token = tokens.password("pel-test-runner", "analyst-a")
    article = f"cup-{secrets.token_hex(4)}"
    asked = ask(live, token, "create_order", article=article, amount=2)
    assert decide_approval(migrator, asked["review_id"], "approved", "tests")
    api = live.gateway.private_apis["synthetic-shop"]
    emergency.request_stop(migrator, "tests")
    try:
        first = live.gateway.jobs.submit(
            _analyst(live), "invoke_private_api",
            {"api": api.id, "action": "create_order", "api_digest": api.digest,
             "parameters_json": canonical({"article": article, "amount": 2}),
             "approval_id": asked["review_id"]},
            side_effect="private_write", idempotency_key=f"api_{asked['review_id'][4:36]}",
        )  # fmt: skip
        wait_for(lambda: state(live.gateway.app_engine, first.id) == "canceled")
    finally:
        emergency.lift(migrator, "tests")
    time.sleep(1.1)  # the gateway reads the flag at most once a second
    done = ask(live, token, "create_order", article=article, amount=2)
    assert done["state"] == "succeeded", done
    assert done["job_id"] != first.id
    assert shop.created == 1
    again = ask(live, token, "create_order", article=article, amount=2)
    assert again["code"] == "APPROVAL_REQUIRED"  # one approval, one call
    assert shop.created == 1


def _analyst(live: LiveReal) -> TrustedContext:
    """Who the first call was made by: the same person, client and grant as over MCP."""
    with live.gateway.app_engine.connect() as db:
        grant = db.execute(text(
            "SELECT id FROM pel.grants WHERE user_id = 'user-analyst-a' AND revoked_at IS NULL "
            "ORDER BY expires_at DESC LIMIT 1")).scalar()  # fmt: skip
    return ctx().model_copy(update={"grant_id": grant, "client_id": "pel-test-runner"})


# --- A2 ----------------------------------------------------------------------------------------


def _approved(migrator: Engine, store: ApprovalStore, uses: int) -> tuple[str, str]:
    digest = secrets.token_hex(32)
    approval = store.request(ctx(), digest, {"action": "test"}, max_uses=uses)
    assert decide_approval(migrator, approval, "approved", "tests")
    return approval, digest


def _job(app_engine: Engine) -> str:
    jobs = PostgresJobStore(app_engine, utc_now)
    job = jobs.submit(ctx(), "mock_long_task", {"duration_ms": 1, "value": 1},
                      side_effect="private_write",
                      idempotency_key=f"r3-{secrets.token_hex(8)}")  # fmt: skip
    jobs.request_cancel(ctx(), job.id)
    return job.id


@pytest.mark.parametrize("uses", [1, 3])
def test_binding_an_approval_to_the_same_job_again_is_not_another_use(
    app_engine: Engine, migrator: Engine, uses: int
) -> None:
    store = ApprovalStore(app_engine, utc_now)
    approval, digest = _approved(migrator, store, uses)
    job = _job(app_engine)
    outcomes: list[object] = []

    def bind() -> None:
        try:
            outcomes.append(store.consume(approval, ctx(), digest, job))
        except Exception as error:
            outcomes.append(type(error).__name__)

    threads = [threading.Thread(target=bind) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert outcomes == [True] * 6
    with app_engine.connect() as db:
        row = db.execute(text("SELECT uses, used_job_id FROM pel.approvals WHERE id = :i"),
                         {"i": approval}).one()  # fmt: skip
    assert (row.uses, row.used_job_id) == ((0, job) if uses == 1 else (1, None))
    other = store.consume(approval, ctx(), digest, _job(app_engine))
    assert other is (uses > 1)  # another job is another use, while any are left


# --- C1 ----------------------------------------------------------------------------------------


def test_reusing_a_result_does_not_keep_it_fresh(
    cached: PostgresJobStore, clock: ShiftClock
) -> None:
    who, request = person(), prompt()
    run(cached, who, request)
    window = POOLS.reuse_seconds("generate_text")
    clock.advance(seconds=window * 0.6)
    assert cached.submit(who, "generate_text", request, side_effect="none").state is (
        JobState.SUCCEEDED)  # fmt: skip
    clock.advance(seconds=window * 0.6)  # the original is now older than the window
    later = cached.submit(who, "generate_text", request, side_effect="none")
    assert later.state is JobState.QUEUED
    cached.request_cancel(who, later.id)
