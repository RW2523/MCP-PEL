"""Durable jobs in PostgreSQL (blueprint 13.3).

Every state change is one conditional UPDATE plus one outbox row in the same transaction, guarded
by the state machine. Workers hold a lease; ``attempts`` is the fencing token, so a worker whose
lease expired cannot complete a job that another worker has since claimed. Times come from the
injected clock so that leases, back-off and deadlines are testable. Statements are composed with
SQLAlchemy Core; no SQL is built from strings.

Reads are owner-scoped: a job belonging to someone else is reported exactly like a job that does
not exist.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import (
    Boolean,
    Connection,
    Engine,
    and_,
    func,
    insert,
    literal_column,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert

from pel_core import lineage
from pel_core.budgets import DiskGuard
from pel_core.clock import Clock
from pel_core.db.tables import job_events, jobs
from pel_core.emergency import NOT_STOPPED
from pel_core.jobs.cache import ExecutionCache
from pel_core.jobs.pools import (
    DEFAULT_DEADLINE_SECONDS,
    DEFAULT_POOL,
    DEFAULT_PRIORITY,
    MAX_PRIORITY,
    PoolConfig,
)
from pel_core.jobs.states import TERMINAL, JobState, check_transition
from pel_core.receipts.canonical import canonical_json
from pel_core.schemas import TrustedContext

MAX_BACKOFF = timedelta(minutes=5)
MAX_CHECKPOINT_BYTES = 64 * 1024
_HOLDING = (JobState.RUNNING.value, JobState.CANCEL_REQUESTED.value)
"""States that occupy a worker in a pool."""
_FIELDS = (
    "id", "tenant_id", "user_id", "agent_id", "client_id", "grant_id", "request_digest",
    "capability", "side_effect", "state", "attempts", "max_attempts", "deferrals",
    "lease_owner", "lease_expires_at", "not_before", "deadline", "request",
    "result", "error_code", "purged_at", "pool", "priority", "checkpoint",
)  # fmt: skip
_SELECTED = tuple(jobs.c[name] for name in _FIELDS)

_logger = logging.getLogger("pel.jobs")


class JobConflict(ValueError):
    """The idempotency key was already used for a different request."""


class JobRefused(ValueError):
    """Admission refused the job (too many unfinished jobs). Carries a fixed reason."""


@dataclass(frozen=True)
class JobLimits:
    """Unfinished jobs allowed at once (P6.2): per person (tenant, user) and per tenant."""

    per_user: int = 8
    per_tenant: int = 32


FAIRNESS_WINDOW = timedelta(minutes=10)
"""Claiming prefers whoever has had the fewest jobs started within this window."""


class StaleLease(RuntimeError):
    """The job changed underneath the caller (lease expired and reclaimed, or state moved)."""


@dataclass(frozen=True)
class Job:
    id: str
    tenant_id: str
    user_id: str
    agent_id: str | None
    client_id: str
    grant_id: str | None
    request_digest: str
    capability: str
    side_effect: str
    state: JobState
    attempts: int
    max_attempts: int
    lease_owner: str | None
    lease_expires_at: datetime | None
    not_before: datetime
    deadline: datetime
    request: dict[str, Any]
    result: dict[str, Any] | None
    error_code: str | None
    purged_at: datetime | None = None
    """Set once the request and result were erased after the retention period (P4.3)."""
    deferrals: int = 0
    """Claims given back to wait for memory. ``attempts`` (the fencing token) counts them too."""
    pool: str = DEFAULT_POOL
    """Worker pool, stamped at submit from the reviewed pool file (E2, ADR-0021)."""
    priority: int = DEFAULT_PRIORITY
    checkpoint: dict[str, Any] | None = None
    """What an earlier attempt saved to resume from (E2); None if nothing was saved."""

    @property
    def terminal(self) -> bool:
        return self.state in TERMINAL

    @property
    def real_attempts(self) -> int:
        """Attempts that actually ran a handler: the number shown to people and retry-limited."""
        return self.attempts - self.deferrals


def _job(row: Any) -> Job:
    values = {name: row[name] for name in _FIELDS}
    return Job(**{**values, "state": JobState(values["state"])})


def request_digest(capability: str, arguments: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json({"c": capability, "a": dict(arguments)})).hexdigest()


def backoff(attempt: int) -> timedelta:
    exponent = min(max(attempt - 1, 0), 16)  # 2**16 s already exceeds the cap
    return min(timedelta(seconds=2**exponent), MAX_BACKOFF)


class JobBell:
    """Wakes this gateway's waiting workers when a job is stored. Only a hint: a job stored by
    another process, or a missed ring, is found at the next ordinary look."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._rings = 0

    @property
    def rings(self) -> int:
        with self._changed:
            return self._rings

    def ring(self) -> None:
        with self._changed:
            self._rings += 1
            self._changed.notify_all()

    def wait(self, heard: int, seconds: float) -> None:
        """Until it rings again after ``heard``, or ``seconds`` have passed."""
        with self._changed:
            if self._rings == heard:
                self._changed.wait(seconds)


class PostgresJobStore:
    def __init__(
        self,
        engine: Engine,
        clock: Clock,
        limits: JobLimits | None = None,
        pools: PoolConfig | None = None,
        disk: DiskGuard | None = None,
        cache: ExecutionCache | None = None,
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._limits = limits
        self.pools = pools
        self.disk = disk
        """Admission on free disk space (final stabilization): below the floor, no new job."""
        self.submitted = JobBell()
        """Rung after each stored job, so that a waiting worker need not finish its pause."""
        self.cache = cache
        """D1 execution cache (ADR-0041); None never reuses a result."""

    def replayable(self, capability: str) -> bool:
        """May a job whose worker was lost run again? From the pool file (R3); without one
        (tests), only the mock capability, which touches nothing."""
        if self.pools is None:
            return capability == "mock_long_task"
        return self.pools.replayable(capability)

    # --- writes inside one transaction -------------------------------------

    def _event(
        self, db: Connection, job_id: str, old: JobState | None, new: JobState, reason: str
    ) -> None:
        db.execute(
            insert(job_events).values(
                job_id=job_id,
                at=self._clock(),
                from_state=old.value if old else None,
                to_state=new.value,
                reason=reason,
            )
        )

    def _move(
        self,
        db: Connection,
        job: Job,
        target: JobState,
        reason: str,
        *,
        fence: tuple[str, int] | None = None,
        **fields: Any,
    ) -> Job:
        """Conditionally move ``job`` to ``target``. Raises StaleLease if the row changed."""
        check_transition(job.state, target)
        condition = and_(jobs.c.id == job.id, jobs.c.state == job.state.value)
        if fence is not None:
            condition = and_(condition, jobs.c.lease_owner == fence[0], jobs.c.attempts == fence[1])
        statement = (
            update(jobs)
            .where(condition)
            .values(state=target.value, updated_at=self._clock(), **fields)
            .returning(*_SELECTED)
        )
        row = db.execute(statement).mappings().first()
        if row is None:
            raise StaleLease(job.id)
        self._event(db, job.id, job.state, target, reason)
        return _job(row)

    def _locked(self, db: Connection, job_id: str) -> Job | None:
        statement = select(*_SELECTED).where(jobs.c.id == job_id).with_for_update()
        row = db.execute(statement).mappings().first()
        return None if row is None else _job(row)

    # --- submission ----------------------------------------------------------

    def submit(
        self,
        ctx: TrustedContext,
        capability: str,
        arguments: Mapping[str, Any],
        *,
        side_effect: str,
        idempotency_key: str | None = None,
        timeout: timedelta | None = None,
        max_attempts: int = 3,
    ) -> Job:
        """Create a queued job, or return an existing one (see ``_submit``), and wake the
        workers once it is stored."""
        job = self._submit(
            ctx, capability, arguments, side_effect=side_effect, idempotency_key=idempotency_key,
            timeout=timeout, max_attempts=max_attempts,
        )  # fmt: skip
        self.submitted.ring()
        return job

    def _submit(
        self,
        ctx: TrustedContext,
        capability: str,
        arguments: Mapping[str, Any],
        *,
        side_effect: str,
        idempotency_key: str | None,
        timeout: timedelta | None,
        max_attempts: int,
    ) -> Job:
        """Create a queued job, or return an existing one.

        With an ``idempotency_key``, the same key always returns the same job (and a different
        request under that key is a conflict). Without one, an identical request returns the job
        only while that job is still unfinished, which absorbs client retries without turning a
        legitimate repeat tomorrow into yesterday's result.

        Jobs with side effects get exactly one attempt: they are never retried automatically.
        The deadline is the capability's own, from the pool file (R2); ``timeout`` overrides it
        only for tests and the mock capability.
        """
        digest = request_digest(capability, arguments)
        now = self._clock()
        job_id = f"job-{secrets.token_hex(16)}"
        pool = self.pools.pool_for(capability) if self.pools else DEFAULT_POOL
        priority = self.pools.priority_for(capability) if self.pools else DEFAULT_PRIORITY
        key = idempotency_key or f"auto-{digest[:32]}-{job_id[4:20]}"
        if timeout is None:
            seconds = (self.pools.deadline_for(capability) if self.pools
                       else DEFAULT_DEADLINE_SECONDS)  # fmt: skip
            timeout = timedelta(seconds=seconds)

        def new_row(cache_key: str | None, reused: Mapping[str, Any] | None = None) -> Any:
            """The new job; a reused one (D1) is written finished, with the earlier result."""
            finished = {} if reused is None else {
                "state": JobState.SUCCEEDED.value, "result": dict(reused["result"]),
                "reused_from": reused["id"],
            }  # fmt: skip
            row = pg_insert(jobs).values(
                cache_key=cache_key,
                id=job_id,
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                agent_id=ctx.agent_id,
                client_id=ctx.client_id,
                grant_id=ctx.grant_id,
                capability=capability,
                side_effect=side_effect,
                request_digest=digest,
                request=dict(arguments),
                idempotency_key=key,
                state=JobState.QUEUED.value,
                attempts=0,
                max_attempts=max_attempts if side_effect == "none" else 1,
                not_before=now,
                deadline=now + timeout,
                created_at=now,
                updated_at=now,
                pool=pool,
                priority=priority,
            )
            if finished:
                row = row.values(**finished)
            return row.on_conflict_do_nothing(
                constraint="jobs_owner_idempotency_key_key"
            ).returning(*_SELECTED)

        if self.disk is not None and not self.disk.ok():
            raise JobRefused("disk_low")  # admission: a nearly full data disk takes no new job
        with self._engine.begin() as db:
            if idempotency_key is None:
                # Serialize identical keyless submits from one principal, then reuse an
                # unfinished identical job if there is one.
                scope = f"{ctx.tenant_id}|{ctx.user_id}|{ctx.agent_id}|{digest}"
                db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(scope, 4))))
                in_flight = self._in_flight(db, ctx, digest)
                if in_flight is not None:
                    return in_flight
            else:
                # Serialize submits with the same key too (R55): otherwise two at once both miss
                # the key, both go through admission, and the repeat can be refused at the limit.
                scope = f"{ctx.tenant_id}|{ctx.user_id}|{ctx.agent_id}|key:{key}"
                db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(scope, 5))))
            # Admission only for a genuinely new job: a repeat (same key, or an identical
            # unfinished request) creates nothing and is never refused.
            repeat = idempotency_key is not None and self._key_exists(db, ctx, key)
            cache_key = None
            if not repeat:
                cache_key = self._cache_key(db, ctx, capability, digest, side_effect)
                if cache_key is not None:
                    reused = self._reuse(db, ctx, capability, cache_key, new_row)
                    if reused is not None:
                        return reused
                self._admit(db, ctx)  # per person and tenant, when limits are set
                self._admit_pool(db, pool)  # per pool, when a pool file is set (E2)
            row = db.execute(new_row(cache_key)).mappings().first()
            if row is not None:
                self._event(db, job_id, None, JobState.QUEUED, "submitted")
                return _job(row)
            existing = (
                db.execute(
                    select(*_SELECTED).where(
                        jobs.c.tenant_id == ctx.tenant_id,
                        jobs.c.user_id == ctx.user_id,
                        jobs.c.agent_id.is_not_distinct_from(ctx.agent_id),
                        jobs.c.idempotency_key == key,
                    )
                )
                .mappings()
                .one()
            )
        if existing["request_digest"] != digest:
            raise JobConflict(key)
        return _job(existing)

    def _cache_key(self, db: Connection, ctx: TrustedContext, capability: str, digest: str,
                   side_effect: str) -> str | None:  # fmt: skip
        """D1 (ADR-0041): only for capabilities the pool file lets reuse, without side effects."""
        if self.cache is None or self.pools is None or side_effect != "none":
            return None
        if not self.pools.reuse_seconds(capability):
            return None
        return self.cache.key(db, ctx, capability, digest)

    def _reuse(self, db: Connection, ctx: TrustedContext, capability: str, cache_key: str,
               new_row: Callable[[str, Mapping[str, Any]], Any]) -> Job | None:  # fmt: skip
        """A new job for the caller, already finished with an earlier identical job's result:
        same key (person, grant, roles, purpose, policy, models, data), succeeded within the
        reuse window, result not yet erased, and no emergency stop in force."""
        if self.pools is None:
            return None
        since = self._clock() - timedelta(seconds=self.pools.reuse_seconds(capability))
        source = (
            db.execute(
                select(jobs.c.id, jobs.c.result)
                .where(
                    jobs.c.tenant_id == ctx.tenant_id,
                    jobs.c.user_id == ctx.user_id,
                    jobs.c.agent_id.is_not_distinct_from(ctx.agent_id),
                    jobs.c.grant_id == ctx.grant_id,
                    jobs.c.capability == capability,
                    jobs.c.cache_key == cache_key,
                    jobs.c.state == JobState.SUCCEEDED.value,
                    jobs.c.updated_at >= since,
                    # Only a result that was really computed in the window: a reused one would
                    # otherwise keep an old result fresh for as long as someone asks.
                    jobs.c.reused_from.is_(None),
                    jobs.c.result.is_not(None),
                    jobs.c.purged_at.is_(None),
                    literal_column(NOT_STOPPED, Boolean),
                )
                .order_by(jobs.c.updated_at.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        if source is None:
            return None
        row = db.execute(new_row(cache_key, dict(source))).mappings().first()
        if row is None:
            return None  # a concurrent identical key won; the normal path returns it
        job = _job(row)
        self._event(db, job.id, None, JobState.SUCCEEDED, "reused")
        self._record_lineage(db, job, job.result)
        return job

    def with_key(self, ctx: TrustedContext, key: str) -> Job | None:
        """The caller's own job under this idempotency key, if there is one."""
        with self._engine.connect() as db:
            row = db.execute(
                select(*_SELECTED).where(
                    jobs.c.tenant_id == ctx.tenant_id,
                    jobs.c.user_id == ctx.user_id,
                    jobs.c.agent_id.is_not_distinct_from(ctx.agent_id),
                    jobs.c.idempotency_key == key,
                )
            ).mappings().first()  # fmt: skip
        return None if row is None else _job(row)

    def _key_exists(self, db: Connection, ctx: TrustedContext, key: str) -> bool:
        return (
            db.execute(
                select(jobs.c.id).where(
                    jobs.c.tenant_id == ctx.tenant_id,
                    jobs.c.user_id == ctx.user_id,
                    jobs.c.agent_id.is_not_distinct_from(ctx.agent_id),
                    jobs.c.idempotency_key == key,
                )
            ).first()
            is not None
        )

    def _admit(self, db: Connection, ctx: TrustedContext) -> None:
        """Refuse a new job beyond the limits. Serialized per tenant, so parallel submits
        cannot both slip under a limit."""
        if self._limits is None:
            return
        db.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"{ctx.tenant_id}|quota", 7)))
        )
        unfinished = jobs.c.state.not_in([s.value for s in TERMINAL])
        per_tenant = db.execute(
            select(func.count()).where(jobs.c.tenant_id == ctx.tenant_id, unfinished)
        ).scalar_one()
        if per_tenant >= self._limits.per_tenant:
            raise JobRefused("tenant_limit")
        per_user = db.execute(
            select(func.count()).where(
                jobs.c.tenant_id == ctx.tenant_id, jobs.c.user_id == ctx.user_id, unfinished
            )
        ).scalar_one()
        if per_user >= self._limits.per_user:
            raise JobRefused("user_limit")

    def _admit_pool(self, db: Connection, pool: str) -> None:
        """Backpressure (E2): refuse a new job while its pool already holds ``max_queued``
        unfinished jobs. Serialized per pool, so parallel submits cannot both slip in."""
        if self.pools is None or pool not in self.pools.pools:
            return
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"pool|{pool}", 8))))
        unfinished = db.execute(
            select(func.count()).where(
                jobs.c.pool == pool, jobs.c.state.not_in([s.value for s in TERMINAL])
            )
        ).scalar_one()
        if unfinished >= self.pools.pools[pool].max_queued:
            raise JobRefused("pool_full")

    def _in_flight(self, db: Connection, ctx: TrustedContext, digest: str) -> Job | None:
        """An unfinished identical job for this principal, if any."""
        statement = (
            select(*_SELECTED)
            .where(
                jobs.c.tenant_id == ctx.tenant_id,
                jobs.c.user_id == ctx.user_id,
                jobs.c.agent_id.is_not_distinct_from(ctx.agent_id),
                jobs.c.request_digest == digest,
                jobs.c.state.not_in([s.value for s in TERMINAL]),
            )
            .order_by(jobs.c.created_at.desc())
            .limit(1)
        )
        row = db.execute(statement).mappings().first()
        return None if row is None else _job(row)

    # --- reads -----------------------------------------------------------------

    def get_for_owner(self, ctx: TrustedContext, job_id: str) -> Job | None:
        """The job, only if it belongs to this tenant, user and agent; otherwise None."""
        statement = select(*_SELECTED).where(
            jobs.c.id == job_id,
            jobs.c.tenant_id == ctx.tenant_id,
            jobs.c.user_id == ctx.user_id,
            jobs.c.agent_id.is_not_distinct_from(ctx.agent_id),
        )
        with self._engine.connect() as db:
            row = db.execute(statement).mappings().first()
        return None if row is None else _job(row)

    def events(self, job_id: str) -> list[tuple[str | None, str, str]]:
        statement = (
            select(job_events.c.from_state, job_events.c.to_state, job_events.c.reason)
            .where(job_events.c.job_id == job_id)
            .order_by(job_events.c.seq)
        )
        with self._engine.connect() as db:
            return [(r[0], r[1], r[2]) for r in db.execute(statement)]

    # --- workers ---------------------------------------------------------------

    @staticmethod
    def _recent_starts(now: datetime) -> Any:
        """How many times this job's owner has had a job start (move to running) within the
        fairness window. Counted from the event log, so heartbeats and other updates do not
        count as starts."""
        other = jobs.alias("other")
        started = job_events.alias("started")
        return (
            select(func.count())
            .select_from(started.join(other, other.c.id == started.c.job_id))
            .where(
                other.c.tenant_id == jobs.c.tenant_id,
                other.c.user_id == jobs.c.user_id,
                started.c.to_state == JobState.RUNNING.value,
                started.c.at > now - FAIRNESS_WINDOW,
            )
            .correlate(jobs)
            .scalar_subquery()
        )

    def _effective_priority(self, now: datetime) -> Any:
        """Base priority plus one per ``aging_seconds`` waited, capped at 9 (E2): a low-priority
        job reaches the top in bounded time, so priorities cannot starve anyone."""
        if self.pools is None:
            return jobs.c.priority
        waited = func.extract("epoch", now - jobs.c.created_at)
        return func.least(
            MAX_PRIORITY, jobs.c.priority + func.floor(waited / self.pools.aging_seconds)
        )

    def running_in_pool(self, pool: str) -> int:
        with self._engine.connect() as db:
            return int(db.execute(select(func.count()).where(
                jobs.c.pool == pool, jobs.c.state.in_(_HOLDING))).scalar_one())  # fmt: skip

    def claim(
        self,
        worker_id: str,
        capabilities: Sequence[str],
        lease: timedelta,
        *,
        pool: str | None = None,
    ) -> Job | None:
        """Claim the next job: highest effective priority, then the person with the fewest recent
        starts, then the oldest. With ``pool``, only that pool's jobs, and never more running at
        once than the pool's ``max_running`` (counted under a per-pool lock)."""
        now = self._clock()
        conditions = [
            jobs.c.state.in_([JobState.QUEUED.value, JobState.RETRY_WAIT.value]),
            jobs.c.not_before <= now,
            jobs.c.deadline > now,
            jobs.c.capability.in_(list(capabilities)),
            literal_column(NOT_STOPPED, Boolean),  # the emergency stop (F1): nothing starts
        ]
        if pool is not None:
            conditions.append(jobs.c.pool == pool)
        statement = (
            select(*_SELECTED)
            .where(*conditions)
            .order_by(
                self._effective_priority(now).desc(),
                self._recent_starts(now),
                jobs.c.created_at,
                jobs.c.id,
            )
            .limit(1)
            .with_for_update(skip_locked=True, of=jobs)
        )
        with self._engine.begin() as db:
            if pool is not None and self.pools is not None and pool in self.pools.pools:
                db.execute(
                    select(func.pg_advisory_xact_lock(func.hashtextextended(f"pool|{pool}", 9)))
                )
                running = db.execute(
                    select(func.count()).where(jobs.c.pool == pool, jobs.c.state.in_(_HOLDING))
                ).scalar_one()
                if running >= self.pools.pools[pool].max_running:
                    return None
            row = db.execute(statement).mappings().first()
            if row is None:
                return None
            job = _job(row)
            return self._move(
                db,
                job,
                JobState.RUNNING,
                "claimed",
                lease_owner=worker_id,
                lease_expires_at=now + lease,
                attempts=job.attempts + 1,
            )

    def heartbeat(self, job: Job, worker_id: str, lease: timedelta) -> bool:
        """Extend the lease. Returns True if cancellation was requested. Raises StaleLease."""
        now = self._clock()
        statement = (
            update(jobs)
            .where(
                jobs.c.id == job.id,
                jobs.c.lease_owner == worker_id,
                jobs.c.attempts == job.attempts,
                jobs.c.state.in_([JobState.RUNNING.value, JobState.CANCEL_REQUESTED.value]),
                jobs.c.lease_expires_at > now,
            )
            .values(lease_expires_at=now + lease, updated_at=now)
            .returning(jobs.c.state)
        )
        with self._engine.begin() as db:
            state = db.execute(statement).scalar_one_or_none()
        if state is None:
            raise StaleLease(job.id)
        return bool(state == JobState.CANCEL_REQUESTED.value)

    def finish(
        self,
        job: Job,
        worker_id: str,
        outcome: JobState,
        *,
        result: Mapping[str, Any] | None = None,
        error_code: str | None = None,
    ) -> Job:
        """Record a worker's final outcome. Fenced: only the current lease holder may do this."""
        if outcome not in (JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELED):
            raise ValueError("a worker can only report succeeded, failed or canceled")
        with self._engine.begin() as db:
            current = self._locked(db, job.id)
            if (
                current is None
                or current.lease_owner != worker_id
                or current.attempts != job.attempts
            ):
                raise StaleLease(job.id)
            finished = self._move(
                db,
                current,
                outcome,
                outcome.value,
                fence=(worker_id, job.attempts),
                lease_owner=None,
                lease_expires_at=None,
                result=dict(result) if result is not None else None,
                error_code=error_code,
            )
            if outcome is JobState.SUCCEEDED:
                self._record_lineage(db, current, result)
            return finished

    def _record_lineage(self, db: Connection, job: Job, result: Mapping[str, Any] | None) -> None:
        """F1 (ADR-0033): the handles the job read and made, with the success itself. A failure
        here is logged and never undoes the result (a savepoint keeps the two apart)."""
        try:
            with db.begin_nested():
                lineage.record(db, at=self._clock(), tenant_id=job.tenant_id, job_id=job.id,
                               capability=job.capability, request=job.request,
                               result=dict(result or {}))  # fmt: skip
        except Exception as error:
            _logger.warning("lineage not recorded for a job: %s", type(error).__name__)

    def defer(self, job: Job, worker_id: str, delay: timedelta, reason: str) -> Job:
        """Give a claimed job back (for example, no memory available) without spending an
        attempt. Fenced like ``finish``.

        ``attempts`` never goes down, so a fencing token (and the attempt number in an execution
        grant) is never reused; the wait is counted in ``deferrals`` instead. If
        cancellation was requested while the job waited, the job ends as canceled: a wait never
        outlives a cancel."""
        with self._engine.begin() as db:
            current = self._locked(db, job.id)
            if (
                current is None
                or current.lease_owner != worker_id
                or current.attempts != job.attempts
            ):
                raise StaleLease(job.id)
            if current.state is JobState.CANCEL_REQUESTED:
                return self._move(
                    db,
                    current,
                    JobState.CANCELED,
                    "canceled",
                    fence=(worker_id, job.attempts),
                    lease_owner=None,
                    lease_expires_at=None,
                    error_code="canceled",
                )
            return self._move(
                db,
                current,
                JobState.RETRY_WAIT,
                reason,
                fence=(worker_id, job.attempts),
                lease_owner=None,
                lease_expires_at=None,
                deferrals=current.deferrals + 1,
                not_before=self._clock() + delay,
            )

    # --- control -----------------------------------------------------------------

    def request_cancel(self, ctx: TrustedContext, job_id: str) -> Job | None:
        """Owner-scoped. Queued work is canceled at once; running work is asked to stop."""
        if self.get_for_owner(ctx, job_id) is None:
            return None
        with self._engine.begin() as db:
            job = self._locked(db, job_id)
            if job is None or job.terminal or job.state is JobState.CANCEL_REQUESTED:
                return job
            if job.state is JobState.RUNNING:
                return self._move(db, job, JobState.CANCEL_REQUESTED, "cancel_requested")
            return self._move(db, job, JobState.CANCELED, "canceled_before_start")

    def cancel_all(self, reason: str) -> dict[str, int]:
        """The emergency stop (F1): queued work is canceled at once, running work is asked to
        stop (its worker ends the step: SIGTERM, the grace period, then kill). A row another
        transaction holds is waited for, never skipped: every job must be reached."""
        canceled = stopping = 0
        with self._engine.begin() as db:
            rows = db.execute(
                select(*_SELECTED)
                .where(jobs.c.state.in_([JobState.QUEUED.value, JobState.RETRY_WAIT.value,
                                         JobState.RUNNING.value]))
                .order_by(jobs.c.id)
                .with_for_update()
            ).mappings().all()  # fmt: skip
            for row in rows:
                job = _job(row)
                if job.state is JobState.RUNNING:
                    self._move(db, job, JobState.CANCEL_REQUESTED, reason)
                    stopping += 1
                else:
                    self._move(db, job, JobState.CANCELED, reason)
                    canceled += 1
        return {"jobs_canceled": canceled, "jobs_stopping": stopping}

    def ask_to_stop(self, job: Job, worker_id: str, reason: str) -> None:
        """The worker running this attempt asks it to stop (an emergency stop it noticed itself);
        nothing happens if it is no longer this worker's or no longer running."""
        with self._engine.begin() as db:
            current = self._locked(db, job.id)
            if (
                current is not None and current.state is JobState.RUNNING
                and current.attempts == job.attempts
            ):  # fmt: skip
                self._move(db, current, JobState.CANCEL_REQUESTED, reason,
                           fence=(worker_id, job.attempts))  # fmt: skip

    def purge_payloads(self, older_than: timedelta) -> int:
        """Erase the request and result of finished jobs last changed before ``older_than``
        ago. The row (state, attempts, digest, timestamps) stays for the audit trail."""
        now = self._clock()
        with self._engine.begin() as db:
            return int(
                db.execute(
                    update(jobs)
                    .where(
                        jobs.c.purged_at.is_(None),
                        jobs.c.state.in_([s.value for s in TERMINAL]),
                        jobs.c.updated_at <= now - older_than,
                    )
                    .values(request={}, result=None, checkpoint=None, purged_at=now)
                ).rowcount
            )

    def save_checkpoint(self, job: Job, worker_id: str, data: Mapping[str, Any]) -> bool:
        """Save a checkpoint for a later attempt (E2). Only the worker holding this attempt's
        lease can write it: a worker whose lease was lost gets False and writes nothing."""
        body = dict(data)
        if len(canonical_json(body)) > MAX_CHECKPOINT_BYTES:
            raise ValueError("checkpoint too large")
        with self._engine.begin() as db:
            changed = db.execute(
                update(jobs)
                .where(
                    jobs.c.id == job.id,
                    jobs.c.state == JobState.RUNNING.value,
                    jobs.c.lease_owner == worker_id,
                    jobs.c.attempts == job.attempts,
                )
                .values(checkpoint=body, updated_at=self._clock())
            ).rowcount
        return bool(changed)

    def reconcile(self) -> int:
        """Recover after crashes: expired leases and passed deadlines. Returns rows changed."""
        now = self._clock()
        statement = (
            select(*_SELECTED)
            .where(
                jobs.c.state.not_in([s.value for s in TERMINAL]),
                or_(
                    jobs.c.deadline <= now,
                    and_(jobs.c.lease_owner.is_not(None), jobs.c.lease_expires_at <= now),
                ),
            )
            .with_for_update(skip_locked=True)
        )
        changed = 0
        released = {"lease_owner": None, "lease_expires_at": None}
        with self._engine.begin() as db:
            for row in db.execute(statement).mappings().all():
                job = _job(row)
                if job.deadline <= now:
                    self._move(
                        db, job, JobState.TIMED_OUT, "deadline_passed",
                        error_code="timeout", **released,
                    )  # fmt: skip
                elif job.state is JobState.CANCEL_REQUESTED:
                    self._move(db, job, JobState.CANCELED, "canceled_worker_lost", **released)
                elif (
                    job.side_effect == "none"
                    and job.real_attempts < job.max_attempts
                    and self.replayable(job.capability)
                ):
                    self._move(
                        db, job, JobState.RETRY_WAIT, "lease_expired_retry",
                        not_before=now + backoff(job.real_attempts), **released,
                    )  # fmt: skip
                else:
                    self._move(
                        db, job, JobState.FAILED, "lease_expired_no_retry",
                        error_code="worker_lost", **released,
                    )  # fmt: skip
                changed += 1
        return changed
