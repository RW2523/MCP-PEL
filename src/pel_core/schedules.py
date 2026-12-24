"""Scheduled tasks (E5a, ADR-0025): a person's recurring job, run under their live grant.

A schedule is a row, not an engine:
- **The rhythm:** every N minutes (at least 15), or daily at a time in a time zone.
- **The work:** one allowed capability (``run_workflow``, ``run_agent``, ``ask``,
  ``generate_text``) with fixed arguments, checked against its input schema when the schedule is
  made.
- **The grant:** the one it was created under.

The gateway's housekeeping fires due schedules. For each run it:
1. resolves the owner again from the registry, under that exact grant (``resolve_job_owner``);
2. calls the capability for them through ``GatewayService.call``, the one authorization path
   every direct call takes (execution, write permit, the capability's own checks, audit);
3. records the job it started, or the refusal.

When the grant expires or is revoked, the role is withdrawn, or the person is deactivated, the
schedule ends and its arguments are erased. A run that the gateway missed while it was down is
run once, never caught up in a burst.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Engine, text

from pel_core.clock import Clock
from pel_core.errors import PelError
from pel_core.jobs.ask import Owners
from pel_core.schemas import TrustedContext
from pel_core.schemas._base import stable_json

SCHEDULABLE = ("run_workflow", "run_agent", "ask", "generate_text")
"""Read-and-compute work that ends in an ordinary job. Never a write to a repository, an artifact
deletion, a live session or anything else with an effect of its own."""
MIN_EVERY_MINUTES = 15
MAX_EVERY_MINUTES = 7 * 24 * 60
MAX_RUNS = 500
MAX_ACTIVE_PER_PERSON = 10
MAX_FAILURES = 3
"""Consecutive refused or failed runs before a schedule ends (a template removed, a permit
withdrawn for that one capability...)."""
RUN_WINDOW = timedelta(minutes=15)
"""How long the identity built for one run is valid (never past the grant)."""


class ScheduleError(ValueError):
    """A schedule that may not be made. Carries a fixed reason."""


class Calls(Protocol):
    def call(self, ctx: TrustedContext | None, name: object, arguments: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Rhythm:
    every_minutes: int | None = None
    daily_at: str | None = None
    timezone: str = "UTC"

    def check(self) -> None:
        if (self.every_minutes is None) == (self.daily_at is None):
            raise ScheduleError("rhythm")
        if self.every_minutes is not None and not (
            MIN_EVERY_MINUTES <= self.every_minutes <= MAX_EVERY_MINUTES
        ):
            raise ScheduleError("rhythm")
        if self.daily_at is not None:
            try:
                time.fromisoformat(self.daily_at)
            except ValueError:
                raise ScheduleError("rhythm") from None
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise ScheduleError("timezone") from None

    def next_after(self, moment: datetime) -> datetime:
        """The first run time strictly after ``moment`` (aware, UTC in and out)."""
        if self.every_minutes is not None:
            return moment + timedelta(minutes=self.every_minutes)
        assert self.daily_at is not None  # noqa: S101 - check() guarantees one rhythm
        zone = ZoneInfo(self.timezone)
        local = moment.astimezone(zone)
        at = time.fromisoformat(self.daily_at)
        candidate = datetime.combine(local.date(), at, tzinfo=zone)
        if candidate <= local:
            candidate = datetime.combine(local.date() + timedelta(days=1), at, tzinfo=zone)
        return candidate.astimezone(moment.tzinfo)


@dataclass(frozen=True)
class Schedule:
    id: str
    capability: str
    every_minutes: int | None
    daily_at: str | None
    timezone: str
    max_runs: int
    runs: int
    failures: int
    next_run_at: datetime | None
    status: str
    ended_reason: str | None
    created_at: datetime


_LIST = text(
    "SELECT id, capability, every_minutes, daily_at, timezone, max_runs, runs, failures, "
    "next_run_at, status, ended_reason, created_at FROM pel.schedules WHERE tenant_id = :tenant "
    "AND user_id = :user AND agent_id IS NOT DISTINCT FROM :agent ORDER BY created_at DESC "
    "LIMIT 50"
)
_RUNS = text(
    "SELECT schedule_id, seq, at, outcome, job_id FROM pel.schedule_runs "
    "WHERE schedule_id = ANY(:ids) ORDER BY seq DESC"
)


class ScheduleStore:
    def __init__(self, engine: Engine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    @staticmethod
    def _owner(ctx: TrustedContext) -> dict[str, Any]:
        return {"tenant": ctx.tenant_id, "user": ctx.user_id, "agent": ctx.agent_id}

    def create(
        self,
        ctx: TrustedContext,
        capability: str,
        arguments: Mapping[str, Any],
        rhythm: Rhythm,
        max_runs: int,
    ) -> Schedule:
        if capability not in SCHEDULABLE:
            raise ScheduleError("capability")
        if ctx.grant_id is None:
            raise ScheduleError("no_grant")  # a schedule lives only as long as a grant
        rhythm.check()
        if not 1 <= max_runs <= MAX_RUNS:
            raise ScheduleError("max_runs")
        now = self._clock()
        schedule_id = f"sch-{secrets.token_hex(16)}"
        with self._engine.begin() as db:
            db.execute(text("SELECT pg_advisory_xact_lock(7201002, hashtext(:u))"),
                       {"u": ctx.user_id})  # fmt: skip
            active = db.execute(
                text(
                    "SELECT count(*) FROM pel.schedules WHERE tenant_id = :tenant AND "
                    "user_id = :user AND status = 'active'"
                ),
                self._owner(ctx),
            ).scalar_one()
            if active >= MAX_ACTIVE_PER_PERSON:
                raise ScheduleError("too_many")
            db.execute(
                text(
                    "INSERT INTO pel.schedules (id, tenant_id, user_id, agent_id, client_id, "
                    "grant_id, capability, arguments, every_minutes, daily_at, timezone, "
                    "max_runs, next_run_at, created_at) VALUES (:id, :tenant, :user, :agent, "
                    ":client, :grant, :capability, CAST(:arguments AS jsonb), :every, :daily, "
                    ":tz, :max_runs, :next, :now)"
                ),
                {
                    **self._owner(ctx),
                    "id": schedule_id,
                    "client": ctx.client_id,
                    "grant": ctx.grant_id,
                    "capability": capability,
                    "arguments": stable_json(dict(arguments)).decode(),
                    "every": rhythm.every_minutes,
                    "daily": rhythm.daily_at,
                    "tz": rhythm.timezone,
                    "max_runs": max_runs,
                    "next": rhythm.next_after(now),
                    "now": now,
                },
            )
        found = self.get(ctx, schedule_id)
        assert found is not None  # noqa: S101 - just inserted in this owner's name
        return found

    def get(self, ctx: TrustedContext, schedule_id: str) -> Schedule | None:
        with self._engine.connect() as db:
            row = db.execute(
                text(
                    "SELECT id, capability, every_minutes, daily_at, timezone, max_runs, runs, "
                    "failures, next_run_at, status, ended_reason, created_at FROM pel.schedules "
                    "WHERE id = :id AND tenant_id = :tenant AND user_id = :user "
                    "AND agent_id IS NOT DISTINCT FROM :agent"
                ),
                {**self._owner(ctx), "id": schedule_id},
            ).first()
        return None if row is None else Schedule(**row._mapping)

    def list(self, ctx: TrustedContext) -> list[tuple[Schedule, list[dict[str, Any]]]]:
        with self._engine.connect() as db:
            schedules = [Schedule(**r._mapping) for r in db.execute(_LIST, self._owner(ctx))]
            runs: dict[str, list[dict[str, Any]]] = {s.id: [] for s in schedules}
            if schedules:
                for r in db.execute(_RUNS, {"ids": list(runs)}):
                    if len(runs[r.schedule_id]) < 5:
                        runs[r.schedule_id].append(
                            {"at": r.at, "outcome": r.outcome, "job_id": r.job_id}
                        )
        return [(s, runs[s.id]) for s in schedules]

    def end(self, ctx: TrustedContext, schedule_id: str, reason: str = "canceled") -> bool:
        with self._engine.begin() as db:
            changed = db.execute(
                text(
                    "UPDATE pel.schedules SET status = 'ended', ended_reason = :reason, "
                    "ended_at = :now, next_run_at = NULL, arguments = '{}'::jsonb WHERE id = :id "
                    "AND tenant_id = :tenant AND user_id = :user "
                    "AND agent_id IS NOT DISTINCT FROM :agent AND status = 'active'"
                ),
                {**self._owner(ctx), "id": schedule_id, "reason": reason, "now": self._clock()},
            ).rowcount
        return bool(changed)


class Scheduler:
    """Fires due schedules. Called from the gateway's housekeeping loop."""

    BATCH = 10

    def __init__(
        self,
        engine: Engine,
        clock: Clock,
        owners: Owners,
        service: Calls,
        idempotent: frozenset[str] = frozenset(),
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._owners = owners
        self._service = service
        self._idempotent = idempotent
        """Capabilities that take an idempotency key: a run that is retried after a crash
        between submitting and recording finds its job instead of starting a second one."""

    def run_due(self) -> int:
        """Run every due schedule once; the number of runs attempted."""
        done = 0
        while True:
            fired = self._one()
            if fired is None:
                return done
            done += 1

    def _one(self) -> str | None:
        now = self._clock()
        with self._engine.begin() as db:
            row = db.execute(
                text(
                    "SELECT id, tenant_id, user_id, agent_id, client_id, grant_id, capability, "
                    "arguments, every_minutes, daily_at, timezone, max_runs, runs, failures "
                    "FROM pel.schedules WHERE status = 'active' AND next_run_at <= :now "
                    "AND NOT EXISTS (SELECT 1 FROM pel.emergency_state WHERE active) "  # F1 stop
                    "ORDER BY next_run_at LIMIT 1 FOR UPDATE SKIP LOCKED"
                ),
                {"now": now},
            ).first()
            if row is None:
                return None
            ctx = self._owners.resolve_job_owner(
                user_id=row.user_id, tenant_id=row.tenant_id, agent_id=row.agent_id,
                client_id=row.client_id, grant_id=row.grant_id, job_id=row.id,
                until=now + RUN_WINDOW,
            )  # fmt: skip
            seq = row.runs + 1
            if ctx is None:
                # The grant expired or was revoked, or the person or device is gone.
                self._finish(db, row.id, "grant_ended", now)
                self._record(db, row.id, seq, now, "grant_ended", None)
                return str(row.id)
            key = f"sch_{row.id[4:]}_{seq}"
            outcome, job_id = self._run(ctx, row.capability, dict(row.arguments), key)
            failures = 0 if outcome == "submitted" else row.failures + 1
            self._record(db, row.id, seq, now, outcome, job_id)
            rhythm = Rhythm(row.every_minutes, row.daily_at, row.timezone)
            if seq >= row.max_runs:
                self._finish(db, row.id, "completed", now, runs=seq, failures=failures)
            elif failures >= MAX_FAILURES:
                self._finish(db, row.id, "failing", now, runs=seq, failures=failures)
            else:
                db.execute(
                    text(
                        "UPDATE pel.schedules SET runs = :runs, failures = :failures, "
                        "next_run_at = :next WHERE id = :id"
                    ),
                    # From now, not from the missed time: no burst of catch-up runs.
                    {
                        "id": row.id,
                        "runs": seq,
                        "failures": failures,
                        "next": rhythm.next_after(now),
                    },
                )
            return str(row.id)

    def _run(
        self, ctx: TrustedContext, capability: str, arguments: dict[str, Any], key: str
    ) -> tuple[str, str | None]:
        call = {**arguments, "wait_seconds": 0}
        if capability in self._idempotent:
            call["idempotency_key"] = key
        try:
            payload = self._service.call(ctx, capability, call)
        except PelError as error:
            return error.code.value.lower(), None
        job = payload.get("job_id")
        return ("submitted", str(job)) if isinstance(job, str) else ("no_job", None)

    @staticmethod
    def _record(db: Any, schedule_id: str, seq: int, at: datetime, outcome: str,
                job_id: str | None) -> None:  # fmt: skip
        db.execute(
            text(
                "INSERT INTO pel.schedule_runs (schedule_id, seq, at, outcome, job_id) "
                "VALUES (:id, :seq, :at, :outcome, :job)"
            ),
            {"id": schedule_id, "seq": seq, "at": at, "outcome": outcome[:40], "job": job_id},
        )

    @staticmethod
    def _finish(db: Any, schedule_id: str, reason: str, at: datetime, *, runs: int | None = None,
                failures: int | None = None) -> None:  # fmt: skip
        db.execute(
            text(
                "UPDATE pel.schedules SET status = 'ended', ended_reason = :reason, "
                "ended_at = :at, next_run_at = NULL, arguments = '{}'::jsonb, "
                "runs = COALESCE(:runs, runs + 1), "
                "failures = COALESCE(:failures, failures) WHERE id = :id"
            ),
            {"id": schedule_id, "reason": reason, "at": at, "runs": runs, "failures": failures},
        )
