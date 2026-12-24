"""Remediation R2 and R3 against PostgreSQL: deadlines and replay come from the reviewed pool
file, per job capability.

R2: every job had a fixed 10-minute deadline from submission, so a coder run allowed 15 minutes,
    or a 10-minute vision session after a cold start, was timed out and its result thrown away.
R3: after a lost worker, every job without a declared side effect was re-run, including ``ask``,
    workflows, agents, document indexing and image generation, whose earlier attempt may already
    have released values, stored files or sent a message. Those now fail as ``worker_lost``; only
    capabilities the pool file marks replayable are retried.
"""

from __future__ import annotations

import secrets
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from pel_core.jobs import JobState, PostgresJobStore
from pel_core.jobs.pools import JOB_CAPABILITIES, load_pools
from pel_core.settings import Settings
from tests.services.test_p3_jobs import ShiftClock, _quiet_queue, clock, ctx
from tests.services.test_p3_jobs import _grants as _grants

pytestmark = pytest.mark.services
__all__ = ["_quiet_queue", "clock"]
POOLS = load_pools(Path("pools/worker_pools_v1.toml"), JOB_CAPABILITIES)


USED = (
    "ask",
    "run_workflow",
    "run_agent",
    "index_document",
    "generate_image",
    "generate_text",
    "search_documents",
    "analyze_image",
    "vision_session",
    "send_agent_notification",
)


@pytest.fixture(autouse=True)
def _settled(migrator: Engine) -> None:
    """Unfinished jobs of these capabilities left by an earlier, interrupted run would be claimed
    instead of this test's own (the analyst's synthetic jobs only)."""
    with migrator.begin() as db:
        db.execute(text(
            "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, lease_expires_at = NULL "
            "WHERE capability = ANY(:c) AND user_id = 'user-analyst-a' AND state NOT IN "
            "('succeeded', 'failed', 'canceled', 'timed_out')"), {"c": list(USED)})  # fmt: skip


@pytest.fixture
def pooled(app_engine: Engine, clock: ShiftClock) -> PostgresJobStore:
    return PostgresJobStore(app_engine, clock, pools=POOLS)


def lose_worker(store: PostgresJobStore, clock: ShiftClock, capability: str) -> JobState:
    job = store.submit(ctx(), capability, {"n": secrets.token_hex(4)}, side_effect="none",
                       idempotency_key=f"k-{secrets.token_hex(8)}", max_attempts=2)  # fmt: skip
    assert store.claim("worker-lost", [capability], timedelta(seconds=5)) is not None
    clock.advance(seconds=6)
    store.reconcile()
    lost = store.get_for_owner(ctx(), job.id)
    assert lost is not None
    return lost.state


@pytest.mark.parametrize(
    "capability", ["ask", "run_workflow", "run_agent", "index_document", "generate_image"]
)
def test_work_whose_outcome_is_uncertain_is_not_rerun(
    pooled: PostgresJobStore, clock: ShiftClock, capability: str
) -> None:
    assert lose_worker(pooled, clock, capability) is JobState.FAILED


@pytest.mark.parametrize("capability", ["generate_text", "search_documents", "analyze_image"])
def test_work_that_is_safe_to_repeat_is_retried(
    pooled: PostgresJobStore, clock: ShiftClock, capability: str
) -> None:
    assert lose_worker(pooled, clock, capability) is JobState.RETRY_WAIT


def test_deadlines_come_from_the_pool_file(pooled: PostgresJobStore, clock: ShiftClock) -> None:
    for capability in ("run_agent", "vision_session", "ask", "send_agent_notification"):
        job = pooled.submit(ctx(), capability, {"n": secrets.token_hex(4)}, side_effect="none",
                            idempotency_key=f"k-{secrets.token_hex(8)}")  # fmt: skip
        expected = timedelta(seconds=POOLS.deadline_for(capability))
        assert abs(job.deadline - clock() - expected) < timedelta(seconds=5), capability
    coder = timedelta(seconds=POOLS.deadline_for("run_agent"))
    assert coder > timedelta(minutes=15)  # the coder profile may run 15 minutes


def test_a_pool_file_whose_deadlines_cannot_hold_the_work_is_refused(
    real_settings: Settings, tmp_path: Path
) -> None:
    """R2: a vision session lasts up to 10 minutes after a cold start; the gateway refuses a
    pool file that would cut it off, rather than time out every long session."""
    from pel_core.gateway.app import StartupError, build_real_gateway

    short = tmp_path / "worker_pools_v1.toml"
    short.write_text(Path("pools/worker_pools_v1.toml").read_text().replace(
        'vision_session = { pool = "vision", priority = 6, deadline_seconds = 1200 }',
        'vision_session = { pool = "vision", priority = 6, deadline_seconds = 600 }'))  # fmt: skip
    with pytest.raises(StartupError, match="vision_session deadline is too short"):
        build_real_gateway(real_settings.model_copy(update={"pool_file": short}))


def test_a_gateway_taking_control_releases_what_a_crashed_one_held(
    real_settings: Settings, migrator: Engine, app_engine: Engine, tmp_path: Path
) -> None:
    """R5: memory reserved by a job of a gateway that crashed stayed reserved until it expired,
    and its scratch folders stayed for ever. A gateway that takes control releases and removes
    them before its own workers start."""
    import httpx2
    from sqlalchemy import text

    from pel_core.adapters.manifests import load_manifest
    from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
    from pel_core.gateway.app import build_real_gateway
    from tests.services.test_p5_documents import FakeOllama
    from tests.services.test_p5_vision import LOCK

    held = f"rsv-{secrets.token_hex(16)}"
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.reservations (id, holder_kind, holder_id, memory_mib, created_at, "
            "expires_at) VALUES (:id, 'job', :job, 512, now(), now() + interval '1 hour')"),
            {"id": held, "job": f"job-{secrets.token_hex(16)}"})  # fmt: skip
    leftover = Path.home() / ".local/share/mcp-pel/work/steps" / f"job-{secrets.token_hex(4)}"
    leftover.mkdir(parents=True)
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(lock=LOCK, transport=httpx2.MockTransport(FakeOllama()),
                            profile=Path("/bin/true"),
                            manifest=manifest.model_copy(update={"resources": small}))  # fmt: skip
    gateway = build_real_gateway(real_settings, adapters={"ollama": adapter})
    try:
        with app_engine.connect() as db:
            reason = db.execute(text("SELECT released_reason FROM pel.reservations WHERE id = :i"),
                                {"i": held}).scalar_one()  # fmt: skip
        assert reason == "released_after_restart"
        assert not leftover.exists()
    finally:
        gateway.close()


def test_a_stopping_gateway_ends_its_running_jobs_at_once(
    pooled: PostgresJobStore, clock: ShiftClock, migrator: Engine
) -> None:
    """R5: a gateway being closed stopped claiming, but a running job (a 10-minute live session)
    kept renewing its lease until the process exited, holding its pool's one slot. Now a stop
    ends it promptly: replayable work goes back to the queue, other work fails as
    ``gateway_stopped`` (never re-run, like a lost worker)."""
    import threading
    import time

    from pel_core.jobs import Job
    from pel_core.jobs.worker import Canceled
    from tests.services.test_p3_jobs import make_worker

    def long_running(job: Job, should_cancel: object) -> dict[str, int]:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if should_cancel():  # type: ignore[operator]
                raise Canceled
            time.sleep(0.02)
        return {"value": 1}

    for capability, ends in (
        ("run_agent", JobState.FAILED),
        ("generate_text", JobState.RETRY_WAIT),
    ):
        job = pooled.submit(ctx(), capability, {"n": secrets.token_hex(4)}, side_effect="none",
                            idempotency_key=f"k-{secrets.token_hex(8)}")  # fmt: skip
        stopping = threading.Event()
        worker = make_worker(pooled, f"w-{secrets.token_hex(4)}", {capability: long_running})
        worker.stopping = stopping
        runner = threading.Thread(target=worker.run_once)
        runner.start()
        time.sleep(0.5)
        started = time.monotonic()
        stopping.set()
        runner.join(timeout=10)
        assert not runner.is_alive()
        assert time.monotonic() - started < 5
        after = pooled.get_for_owner(ctx(), job.id)
        assert after is not None
        assert after.state is ends, capability
        if ends is JobState.FAILED:
            assert after.error_code == "gateway_stopped"
        with migrator.begin() as db:  # settle it, so later tests claim only their own jobs
            db.execute(text("UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, "
                            "lease_expires_at = NULL WHERE id = :j AND state = 'retry_wait'"),
                       {"j": job.id})  # fmt: skip
