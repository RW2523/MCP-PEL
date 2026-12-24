"""Metadata-only decision log.

An audit event says who asked for what and how it was decided. It has no field
that could hold arguments, results, prompts or tokens. This in-memory log serves test
mode (events also go to the ``pel.audit`` logger as JSON lines); real mode uses the
durable, hash-chained ``PostgresAuditLog`` (ADR-0007).
"""

from __future__ import annotations

import logging
import uuid
from collections import deque
from typing import Literal, Protocol

from pel_core.schemas import (
    Contract,
    ErrorCode,
    Identifier,
    ReasonCode,
    ReleaseFormat,
    TrustedContext,
    UtcDatetime,
)
from pel_core.schemas.capability import CapabilityName

AUDIT_LOGGER = "pel.audit"
_logger = logging.getLogger(AUDIT_LOGGER)


class AuditEvent(Contract):
    event_id: Identifier
    at: UtcDatetime
    action: Literal["discover", "call"]
    outcome: Literal["allowed", "denied", "error"]
    user_id: Identifier | None = None
    tenant_id: Identifier | None = None
    client_id: Identifier | None = None
    session_id: Identifier | None = None
    capability: CapabilityName | None = None
    """Only ever a registered capability name. An unknown requested name is recorded as None,
    because the requested name is attacker-controlled text."""
    error_code: ErrorCode | None = None
    reason: ReasonCode | None = None
    policy_id: Identifier | None = None
    decision_ids: tuple[Identifier, ...] = ()
    release_format: ReleaseFormat | None = None
    receipt_id: Identifier | None = None
    resource: Identifier | None = None
    """Which resource a managed view showed (the HR view's department), as a validated name;
    never free text and never a person (remediation: HR audit)."""


class AuditSink(Protocol):
    def record(self, event: AuditEvent) -> None:
        """Persist the event. Raising means the caller must not release anything."""
        ...


def new_event_id() -> str:
    return f"evt-{uuid.uuid4().hex}"


def identity_fields(ctx: TrustedContext | None) -> dict[str, str | None]:
    if ctx is None:
        return {"user_id": None, "tenant_id": None, "client_id": None, "session_id": None}
    return {
        "user_id": ctx.user_id,
        "tenant_id": ctx.tenant_id,
        "client_id": ctx.client_id,
        "session_id": ctx.session_id,
    }


class AuditLog:
    """Bounded in-memory log that also emits each event as one JSON line."""

    def __init__(self, capacity: int = 10_000) -> None:
        self._events: deque[AuditEvent] = deque(maxlen=capacity)

    def record(self, event: AuditEvent) -> None:
        self._events.append(event)
        _logger.info(event.model_dump_json(exclude_none=True))

    @property
    def events(self) -> tuple[AuditEvent, ...]:
        return tuple(self._events)
