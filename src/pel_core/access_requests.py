"""Access requests (F1, ADR-0033): a person asks the owner for a purpose grant.

A request grants nothing. It is a row the owner reads and decides with ``pelctl``
(``approve-access-request`` issues the grant through the same code as ``issue-grant``;
``deny-access-request``); the gateway can only add and read rows (migration 0024). Only a person
may ask, for themself: never a delegated agent, and only for a purpose some policy gives one of
their roles. At most ``MAX_PENDING`` open requests per person; each lapses after ``LIFETIME``.
"""

from __future__ import annotations

import secrets
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, text

from pel_core.clock import Clock
from pel_core.errors import PelError
from pel_core.policy import PolicySet
from pel_core.schemas import ErrorCode, ReasonCode, TrustedContext

MAX_PENDING = 5
LIFETIME = timedelta(days=7)
MAX_MINUTES = 24 * 60


def requestable_purposes(policies: PolicySet) -> dict[str, frozenset[str]]:
    """Each grant purpose some policy names, with the roles that policy is for."""
    found: dict[str, set[str]] = {}
    for document in policies.documents:
        if document.purpose is not None:
            found.setdefault(document.purpose, set()).update(document.roles)
    return {purpose: frozenset(roles) for purpose, roles in found.items()}


@dataclass(frozen=True)
class AccessRequest:
    id: str
    purpose: str
    minutes: int
    status: str
    """``pending``, ``approved``, ``denied`` or ``expired`` (a pending one past its time)."""
    requested_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    grant_id: str | None


class AccessRequests:
    def __init__(self, engine: Engine, clock: Clock, purposes: dict[str, Collection[str]]) -> None:
        self._engine = engine
        self._clock = clock
        self._purposes = {p: frozenset(r) for p, r in purposes.items()}

    def request(
        self, ctx: TrustedContext, purpose: str, minutes: int, reason: str
    ) -> AccessRequest:
        if ctx.agent_id is not None or ctx.delegation_parent is not None:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.EXPLICIT_DENY)  # people only
        if not self._purposes.get(purpose, frozenset()) & ctx.roles:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        if not 1 <= minutes <= MAX_MINUTES or not 0 < len(reason) <= 300:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        if any(ord(c) < 32 or ord(c) == 127 for c in reason):
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        now = self._clock()
        request_id = f"areq-{secrets.token_hex(16)}"
        with self._engine.begin() as db:
            # One person's requests are counted and added one at a time (no race past the cap).
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:u, 24))"),
                       {"u": ctx.user_id})  # fmt: skip
            pending = db.execute(text(
                "SELECT count(*) FROM pel.access_requests WHERE user_id = :u "
                "AND status = 'pending' AND expires_at > :now"
            ), {"u": ctx.user_id, "now": now}).scalar_one()  # fmt: skip
            if pending >= MAX_PENDING:
                raise PelError(ErrorCode.QUOTA_EXCEEDED, ReasonCode.QUOTA_EXCEEDED)
            db.execute(text(
                "INSERT INTO pel.access_requests (id, tenant_id, user_id, client_id, purpose, "
                "minutes, reason, requested_at, expires_at) VALUES (:id, :t, :u, :c, :p, :m, "
                ":r, :now, :until)"
            ), {"id": request_id, "t": ctx.tenant_id, "u": ctx.user_id, "c": ctx.client_id,
                "p": purpose, "m": minutes, "r": reason, "now": now,
                "until": now + LIFETIME})  # fmt: skip
        return AccessRequest(request_id, purpose, minutes, "pending", now, now + LIFETIME,
                             None, None)  # fmt: skip

    def mine(self, ctx: TrustedContext, limit: int = 20) -> list[AccessRequest]:
        now = self._clock()
        with self._engine.connect() as db:
            rows = db.execute(text(
                "SELECT id, purpose, minutes, status, requested_at, expires_at, decided_at, "
                "grant_id FROM pel.access_requests WHERE user_id = :u AND tenant_id = :t "
                "ORDER BY requested_at DESC LIMIT :n"
            ), {"u": ctx.user_id, "t": ctx.tenant_id, "n": limit}).all()  # fmt: skip
        return [
            AccessRequest(
                r.id, r.purpose, r.minutes,
                "expired" if r.status == "pending" and r.expires_at <= now else r.status,
                r.requested_at, r.expires_at, r.decided_at, r.grant_id,
            )
            for r in rows
        ]  # fmt: skip
