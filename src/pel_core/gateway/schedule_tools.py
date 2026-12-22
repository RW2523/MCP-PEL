"""Handlers for scheduled tasks (E5a, ADR-0025): make, list and cancel one's own schedules."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any

from jsonschema import Draft202012Validator
from pydantic import Field, JsonValue

from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.policy.engine import PolicyEngine
from pel_core.schedules import (
    MAX_EVERY_MINUTES,
    MAX_RUNS,
    MIN_EVERY_MINUTES,
    SCHEDULABLE,
    Rhythm,
    Schedule,
    ScheduleError,
    ScheduleStore,
)
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

Payload = dict[str, JsonValue]
_REASON = {
    "no_grant": ReasonCode.GRANT_NO_LONGER_VALID,
    "too_many": ReasonCode.QUOTA_EXCEEDED,
}


class CreateRequest(Contract):
    capability: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,40}$")]
    arguments: dict[str, JsonValue]
    every_minutes: Annotated[int | None, Field(ge=MIN_EVERY_MINUTES, le=MAX_EVERY_MINUTES)] = None
    daily_at: Annotated[str | None, Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")] = None
    timezone: Annotated[str, Field(pattern=r"^[A-Za-z_]+(/[A-Za-z0-9_+-]+)*$", max_length=64)] = (
        "UTC"
    )
    max_runs: Annotated[int, Field(ge=1, le=MAX_RUNS)] = 30


class ScheduleRef(Contract):
    schedule_id: Annotated[str, Field(pattern=r"^sch-[0-9a-f]{32}$")]


class NoArguments(Contract):
    pass


def _time(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat(timespec="seconds")


def _public(schedule: Schedule, runs: list[dict[str, Any]] | None = None) -> dict[str, JsonValue]:
    shown: dict[str, JsonValue] = {
        "schedule_id": schedule.id,
        "capability": schedule.capability,
        "every_minutes": schedule.every_minutes,
        "daily_at": schedule.daily_at,
        "timezone": schedule.timezone,
        "max_runs": schedule.max_runs,
        "runs": schedule.runs,
        "status": schedule.status,
        "ended_reason": schedule.ended_reason,
        "next_run_at": _time(schedule.next_run_at),
    }
    if runs is not None:
        shown["recent_runs"] = [
            {"at": _time(r["at"]), "outcome": r["outcome"], "job_id": r["job_id"]} for r in runs
        ]
    return shown


class ScheduleTools:
    def __init__(
        self,
        store: ScheduleStore,
        policy: PolicyEngine,
        schemas: Mapping[str, Mapping[str, Any]],
    ) -> None:
        self._store = store
        self._policy = policy
        self._schemas = schemas

    def schedule_task(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(CreateRequest, arguments, max_bytes=8_000)
        schema = self._schemas.get(request.capability)
        if request.capability not in SCHEDULABLE or schema is None:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        if {"wait_seconds", "idempotency_key"} & set(request.arguments):
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)  # set per run
        if not Draft202012Validator(dict(schema)).is_valid(request.arguments):
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        # The person must be allowed the work itself now; each run is checked again in full.
        if not self._policy.allow_execution(ctx, request.capability).allowed:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        if not self._policy.authorize_effect(ctx, request.capability).allowed:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        rhythm = Rhythm(request.every_minutes, request.daily_at, request.timezone)
        try:
            made = self._store.create(
                ctx, request.capability, request.arguments, rhythm, request.max_runs
            )
        except ScheduleError as error:
            reason = _REASON.get(str(error), ReasonCode.INVALID_INPUT)
            code = ErrorCode.POLICY_DENIED if str(error) == "no_grant" else ErrorCode.INVALID_SCHEMA
            if str(error) == "too_many":
                code = ErrorCode.QUOTA_EXCEEDED
            raise PelError(code, reason) from None
        return _public(made)

    def list_schedules(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(NoArguments, arguments)
        return {"schedules": [_public(s, runs) for s, runs in self._store.list(ctx)]}

    def cancel_schedule(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(ScheduleRef, arguments)
        if self._store.get(ctx, request.schedule_id) is None:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        self._store.end(ctx, request.schedule_id)
        found = self._store.get(ctx, request.schedule_id)
        assert found is not None  # noqa: S101 - checked above, owner-scoped
        return _public(found)
