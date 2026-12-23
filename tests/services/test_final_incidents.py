"""Final stabilization: a severe violation quarantines its job (blueprint threat model).

"Severe violations fail closed, emit non-sensitive reason, alert authorized administrator and
quarantine affected job." Here against PostgreSQL: the worker records the incident with codes
only, the job fails as ``quarantined`` with no result, its stored files are withheld from their
own owner, and a finished job found afterwards loses its stored result too.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.artifacts import ArtifactStore
from pel_core.clock import utc_now
from pel_core.incidents import Incidents, SecurityIncident
from pel_core.jobs import JobState, PostgresJobStore
from pel_core.jobs.grants import GrantVerifier, SignedGrant
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Worker
from tests.services.test_p3_grants import (  # noqa: F401 - fixtures
    CAP,
    ShiftClock,
    clock,
    issuer_for,
    owner,
    store,
)

pytestmark = pytest.mark.services


def _incident(app_engine: Engine, job_id: str) -> Any:
    with app_engine.connect() as db:
        return db.execute(text(
            "SELECT kind, reason, capability, quarantined FROM pel.security_incidents "
            "WHERE job_id = :j"), {"j": job_id}).one_or_none()  # fmt: skip


def test_a_severe_violation_quarantines_the_job_and_its_files(
    app_engine: Engine,
    clock: ShiftClock,  # noqa: F811
    store: PostgresJobStore,  # noqa: F811
    tmp_path: Path,
) -> None:
    issuer = issuer_for(app_engine, clock)
    verifier = GrantVerifier({issuer.key_id: issuer.public_key}, clock)
    artifacts = ArtifactStore(app_engine, tmp_path / "artifacts", utc_now)
    stored: list[str] = []

    def tampered(job: Job, should_cancel: Any, grant: SignedGrant) -> dict[str, Any]:
        record = artifacts.put(owner(), b"\x89PNG partial", media_type="image/png", label="L2",
                               ttl=timedelta(hours=1), job_id=job.id)  # fmt: skip
        stored.append(record.id)
        raise SecurityIncident("forged_or_expired_grant", "step_rejected_grant")

    submitted = store.submit(owner(), CAP, {"duration_ms": 10, "value": 1}, side_effect="none",
                             idempotency_key=f"inc-{secrets.token_hex(8)}")  # fmt: skip
    assert artifacts.read(owner(), "art-" + "0" * 32) is None
    worker = Worker(store, "worker-incident", {}, issuer=issuer, verifier=verifier,
                    lease=timedelta(seconds=10), heartbeat_every=0.1,
                    incidents=Incidents(app_engine, utc_now),
                    granted_handlers={CAP: tampered})  # fmt: skip
    done = worker.run_once()
    assert done is not None
    assert done.id == submitted.id
    assert done.state is JobState.FAILED
    assert done.error_code == "quarantined"
    assert done.result is None
    row = _incident(app_engine, done.id)
    assert (row.kind, row.reason, row.capability, row.quarantined) == (
        "forged_or_expired_grant", "step_rejected_grant", CAP, True)  # fmt: skip
    # The file the job wrote is withheld even from its own owner.
    assert stored
    assert artifacts.read(owner(), stored[0]) is None
    assert artifacts.describe(owner(), stored[0]) is None
    assert stored[0] not in {a.id for a in artifacts.list_for_owner(owner())}


def test_a_finished_job_found_afterwards_loses_its_result(
    app_engine: Engine,
    clock: ShiftClock,  # noqa: F811
    store: PostgresJobStore,  # noqa: F811
) -> None:
    issuer = issuer_for(app_engine, clock)
    verifier = GrantVerifier({issuer.key_id: issuer.public_key}, clock)
    store.submit(owner(), CAP, {"duration_ms": 10, "value": 7}, side_effect="none",
                 idempotency_key=f"inc-{secrets.token_hex(8)}")  # fmt: skip
    worker = Worker(store, "worker-incident-2", {}, issuer=issuer, verifier=verifier,
                    lease=timedelta(seconds=10), heartbeat_every=0.1,
                    granted_handlers={CAP: lambda *_: {"value": 7}})  # fmt: skip
    done = worker.run_once()
    assert done is not None
    assert done.state is JobState.SUCCEEDED
    Incidents(app_engine, utc_now).record("output_schema_violation", "schema_mismatch",
                                          capability="get_job_result", job_id=done.id)  # fmt: skip
    after = store.get_for_owner(owner(), done.id)
    assert after is not None
    assert after.result is None
    assert after.error_code == "quarantined"
    assert _incident(app_engine, done.id).quarantined is True


def test_an_incident_is_recorded_with_codes_only(app_engine: Engine) -> None:
    incidents = Incidents(app_engine, utc_now)
    made = incidents.record("egress_refused", "salary of user-hr-b is 120000",
                            capability="Robert'); DROP", job_id="not-a-job")  # fmt: skip
    with app_engine.connect() as db:
        row = db.execute(text("SELECT reason, capability, job_id, quarantined FROM "
                              "pel.security_incidents WHERE id = :i"), {"i": made}).one()  # fmt: skip
    assert (row.reason, row.capability, row.job_id, row.quarantined) == (
        "severe", None, None, False)  # fmt: skip
