"""E5a scheduled tasks over HTTP (ADR-0025): real tokens, grants, Cedar, the job system and the
gateway's one authorization path; Ollama is the P5 fake, so ``generate_text`` jobs are cheap.

Time is moved forward for the scheduler only (a ``Scheduler`` on a shifted clock), so a 15-minute
rhythm fires at once; the registry still checks grants against the real time.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.cli import revoke_grant
from pel_core.clock import utc_now
from pel_core.gateway.app import build_real_gateway
from pel_core.schedules import Scheduler
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_p5_vision import LOCK, FakeVision

pytestmark = pytest.mark.services
TEXT = {"prompt": "Write one sentence about lighthouses.", "max_tokens": 32}


@pytest.fixture
def live(real_settings: Settings) -> Iterator[LiveReal]:
    fake = FakeVision()
    fake.reply = "Lighthouses guide ships."
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(fake), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    yield from serve(build_real_gateway(real_settings, adapters={"ollama": adapter}), real_settings)


def later(live: LiveReal, app_engine: Engine, minutes: int) -> Scheduler:
    """The scheduler as it will be ``minutes`` from now."""
    gateway = live.gateway
    return Scheduler(app_engine, lambda: utc_now() + timedelta(minutes=minutes), gateway.owners,
                     gateway.service, idempotent=frozenset({"generate_text"}))  # fmt: skip


def schedule(live: LiveReal, token: str, **arguments: Any) -> dict[str, Any]:
    body = {"capability": "generate_text", "arguments": TEXT, "every_minutes": 15, **arguments}
    return dict(live.call(token, "schedule_task", body)["structuredContent"])


def runs(app_engine: Engine, schedule_id: str) -> list[tuple[str, str | None]]:
    with app_engine.connect() as db:
        rows = db.execute(
            text(
                "SELECT outcome, job_id FROM pel.schedule_runs WHERE schedule_id = :s ORDER BY seq"
            ),
            {"s": schedule_id},
        ).all()
    return [(r.outcome, r.job_id) for r in rows]


def test_a_schedule_runs_ordinary_jobs_until_its_last_run(
    live: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    made = schedule(live, token, max_runs=2)
    assert made["status"] == "active", made
    assert made["runs"] == 0
    assert later(live, app_engine, 16).run_due() >= 1
    (first,) = runs(app_engine, made["schedule_id"])
    assert first[0] == "submitted"
    assert first[1] is not None
    # The job is the person's own, ordinary job.
    status = live.call(token, "get_job_status", {"job_id": first[1]})["structuredContent"]
    assert status["state"] in {"queued", "running", "succeeded"}
    later(live, app_engine, 32).run_due()
    listed = live.call(token, "list_schedules", {})["structuredContent"]["schedules"]
    mine = next(s for s in listed if s["schedule_id"] == made["schedule_id"])
    assert mine["status"] == "ended"
    assert mine["ended_reason"] == "completed"
    assert [r["outcome"] for r in mine["recent_runs"]] == ["submitted", "submitted"]
    with app_engine.connect() as db:
        saved = db.execute(text("SELECT arguments FROM pel.schedules WHERE id = :s"),
                           {"s": made["schedule_id"]}).scalar_one()  # fmt: skip
    assert saved == {}  # an ended schedule keeps no prompt


def test_a_schedule_ends_with_its_grant(
    live: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    made = schedule(live, token)
    revoke_grant(migrator, grant)
    later(live, app_engine, 16).run_due()
    assert runs(app_engine, made["schedule_id"]) == [("grant_ended", None)]
    with app_engine.connect() as db:
        row = db.execute(
            text("SELECT status, ended_reason, arguments FROM pel.schedules WHERE id = :s"),
            {"s": made["schedule_id"]},
        ).one()
    assert tuple(row) == ("ended", "grant_ended", {})


def test_a_schedule_needs_a_grant_and_valid_allowed_work(
    live: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    bad: list[dict[str, Any]] = [
        {"arguments": {"prompt": ""}},  # fails generate_text's own schema
        {"arguments": {**TEXT, "wait_seconds": 20}},  # set per run, never by the caller
        {"arguments": TEXT, "every_minutes": 5},
        {"capability": "apply_code_change", "arguments": {"change_id": "chg-" + "0" * 32}},
        {"capability": "delete_artifact", "arguments": {"artifact_id": "art-" + "0" * 32}},
        {"arguments": TEXT, "every_minutes": None, "daily_at": "09:00", "timezone": "Mars/X"},
    ]
    for change in bad:
        body = {k: v for k, v in change.items() if v is not None}
        refused = schedule(live, token, **body)
        assert refused.get("code") == "INVALID_SCHEMA", (change, refused)
    revoke_grant(migrator, grant)
    token = tokens.password("pel-test-runner", "analyst-a")
    no_grant = schedule(live, token)
    assert no_grant["code"] == "POLICY_DENIED"


def test_nobody_else_sees_or_cancels_a_schedule(
    live: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    new_grant(migrator, "user-employee-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    made = schedule(live, token, daily_at="09:00", every_minutes=None, timezone="Europe/Berlin")
    assert made["daily_at"] == "09:00"
    other = tokens.password("pel-test-runner", "employee-a")
    listed = live.call(other, "list_schedules", {})["structuredContent"]["schedules"]
    assert made["schedule_id"] not in {s["schedule_id"] for s in listed}
    refused = live.call(other, "cancel_schedule", {"schedule_id": made["schedule_id"]})
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    ended = live.call(token, "cancel_schedule", {"schedule_id": made["schedule_id"]})
    assert ended["structuredContent"]["status"] == "ended"
    assert ended["structuredContent"]["ended_reason"] == "canceled"


def test_runs_that_keep_being_refused_end_the_schedule(
    live: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    made = schedule(live, token)
    with migrator.begin() as db:  # the saved work becomes invalid (as if a template were removed)
        db.execute(text("UPDATE pel.schedules SET arguments = '{\"prompt\": \"\"}' WHERE id = :s"),
                   {"s": made["schedule_id"]})  # fmt: skip
    for minutes in (16, 32, 48):
        later(live, app_engine, minutes).run_due()
    outcomes = [o for o, _ in runs(app_engine, made["schedule_id"])]
    assert outcomes == ["invalid_schema"] * 3
    listed = live.call(token, "list_schedules", {})["structuredContent"]["schedules"]
    mine = next(s for s in listed if s["schedule_id"] == made["schedule_id"])
    assert (mine["status"], mine["ended_reason"]) == ("ended", "failing")
