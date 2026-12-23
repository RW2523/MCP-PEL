"""Final stabilization: a long job's confined steps present a grant that is valid now.

A job's first execution grant lives only as long as its lease (seconds). The worker re-checks the
owner and policy every few seconds and issues a fresh grant; a confined adapter step checks the
grant's time window itself (ADR-0029), so it must get the fresh one. Before the fix, every step
that started after the first lease ran out was refused: live-vision frames after ten seconds,
later planner rounds, agent turns. And once authorization ends, no fresh grant appears.
"""

from __future__ import annotations

import secrets
import time
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine

from pel_core.jobs import JobState, PostgresJobStore
from pel_core.jobs.grants import GrantVerifier, SignedGrant
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Worker, current_grant
from tests.services.test_p3_grants import (  # noqa: F401 - fixtures
    CAP,
    ShiftClock,
    clock,
    issuer_for,
    owner,
    store,
)

pytestmark = pytest.mark.services


def test_a_job_running_past_its_lease_hands_its_steps_a_fresh_valid_grant(
    app_engine: Engine,
    clock: ShiftClock,  # noqa: F811
    store: PostgresJobStore,  # noqa: F811
) -> None:
    # ShiftClock is real time (plus an offset, unused here): the first grant must really expire.
    issuer = issuer_for(app_engine, clock)
    verifier = GrantVerifier({issuer.key_id: issuer.public_key}, clock)
    seen: dict[str, Any] = {}

    def long_handler(job: Job, should_cancel: Any, grant: SignedGrant) -> dict[str, Any]:
        time.sleep(3.0)  # longer than the 1 s lease the grant was issued for
        latest = current_grant(grant)
        seen["first_valid_now"] = verifier.signed_body(grant) is not None
        seen["latest_valid_now"] = verifier.signed_body(latest) is not None
        seen["latest_is_newer"] = latest.grant_id != grant.grant_id
        seen["latest_binds_the_job"] = verifier.verify(latest, job)
        return {"value": 1}

    store.submit(owner(), CAP, {"duration_ms": 10, "value": 1}, side_effect="none",
                 idempotency_key=f"steps-{secrets.token_hex(8)}")  # fmt: skip
    worker = Worker(store, "worker-steps", {}, issuer=issuer, verifier=verifier,
                    lease=timedelta(seconds=1), heartbeat_every=0.1, reauthorize_every=0.3,
                    granted_handlers={CAP: long_handler})  # fmt: skip
    done = worker.run_once()
    assert done is not None
    assert done.state is JobState.SUCCEEDED
    assert seen == {"first_valid_now": False, "latest_valid_now": True,
                    "latest_is_newer": True, "latest_binds_the_job": True}  # fmt: skip


def test_outside_a_running_job_the_grant_is_returned_unchanged() -> None:
    lone = SignedGrant("grant-not-running", "key", "{}", "sig")
    assert current_grant(lone) is lone
