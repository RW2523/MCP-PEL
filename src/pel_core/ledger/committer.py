"""Atomic check-and-release: ledger checks, receipt, disclosure event and audit record together.

``commit`` either does all of these or none of them:

1. re-check that the grant, user and client are still valid (revocation and expiry apply to a
   release that is already in flight);
2. apply the budget and differencing rules against the ledger;
3. sign a receipt that covers the response digest and the audit-chain head;
4. append the disclosure event, the receipt and the audit record.

Two implementations share the same steps: PostgreSQL (real mode), where the steps run in one
transaction under advisory locks, and memory (test mode), where they run under a process lock.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import Connection, Engine, text

from pel_core.audit.chain import GENESIS, chain_hash
from pel_core.audit.log import AuditEvent, AuditSink
from pel_core.audit.postgres import INSERT_AUDIT, canonical_event, locked_head
from pel_core.clock import Clock
from pel_core.errors import PelError
from pel_core.ledger.rules import check_disclosure
from pel_core.receipts import RECEIPT_FORMAT, ReceiptSigner, response_digest
from pel_core.schemas import (
    ErrorCode,
    OutputContract,
    PolicyDecision,
    ReasonCode,
    ReleaseEnvelope,
    ReleaseFormat,
    ReleaseInfo,
    TrustedContext,
)

AuditFactory = Callable[[str], AuditEvent]
"""Builds the 'allowed' audit event once the receipt id is known."""


@dataclass(frozen=True)
class Disclosure:
    """Everything the ledger needs about one prospective release. Stays inside the boundary."""

    ctx: TrustedContext
    capability: str
    capability_version: str
    adapter_id: str
    resource: str
    operation: str
    field: str
    members: frozenset[str]
    decision: PolicyDecision
    decision_ids: tuple[str, ...]
    policy_hash: str


class ReleaseCommitter(Protocol):
    def commit(
        self, disclosure: Disclosure, envelope: ReleaseEnvelope, audit: AuditFactory
    ) -> ReleaseEnvelope:
        """Record and return the release with its receipt id, or raise RELEASE_DENIED."""
        ...


class _Tx(Protocol):
    def principal_still_valid(self, ctx: TrustedContext, now: datetime) -> bool: ...
    def budget_used(self, ctx: TrustedContext, resource: str) -> int: ...
    def earlier_cohorts(
        self, ctx: TrustedContext, resource: str, field: str
    ) -> list[frozenset[str]]: ...
    def predicate_repeats(self, ctx: TrustedContext, disclosure: Disclosure) -> int: ...
    def audit_head(self) -> str: ...
    def insert(
        self,
        disclosure: Disclosure,
        receipt: Any,
        now: datetime,
        audit_row: tuple[str, str, str, str],
        audit_at: datetime | None = None,
    ) -> None: ...


def _deny(reason: ReasonCode) -> PelError:
    return PelError(ErrorCode.RELEASE_DENIED, reason)


def _commit(
    tx: _Tx,
    disclosure: Disclosure,
    envelope: ReleaseEnvelope,
    audit: AuditFactory,
    signer: ReceiptSigner,
    now: datetime,
) -> tuple[ReleaseEnvelope, AuditEvent]:
    ctx = disclosure.ctx
    contract: OutputContract | None = disclosure.decision.output_contract
    if contract is None or ctx.grant_id is None or ctx.purpose is None:
        raise _deny(ReasonCode.RELEASE_NOT_AUTHORIZED)
    if not tx.principal_still_valid(ctx, now):
        raise _deny(ReasonCode.GRANT_NO_LONGER_VALID)
    refusal = check_disclosure(
        members=disclosure.members,
        contract=contract,
        budget_used=tx.budget_used(ctx, disclosure.resource),
        earlier_cohorts=tx.earlier_cohorts(ctx, disclosure.resource, disclosure.field),
        predicate_repeats=(
            tx.predicate_repeats(ctx, disclosure)
            if envelope.release.format is ReleaseFormat.BOOLEAN
            else None
        ),
    )
    if refusal is not None:
        raise _deny(refusal)

    receipt_id = f"rcpt-{uuid.uuid4().hex}"
    released = ReleaseEnvelope(
        result=envelope.result,
        release=ReleaseInfo(
            format=envelope.release.format,
            policy_id=envelope.release.policy_id,
            receipt_id=receipt_id,
        ),
    )
    audit_head = tx.audit_head()
    body = {
        "format": RECEIPT_FORMAT,
        "receipt_id": receipt_id,
        "key_id": signer.key_id,
        "issued_at": now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "tenant_id": ctx.tenant_id,
        "user_id": ctx.user_id,
        "agent_id": ctx.agent_id,
        "client_id": ctx.client_id,
        "grant_id": ctx.grant_id,
        "purpose": ctx.purpose,
        "recipient_profile": ctx.recipient_profile.value,
        "capability": disclosure.capability,
        "capability_version": disclosure.capability_version,
        "adapter": disclosure.adapter_id,
        "policy_id": envelope.release.policy_id,
        "policy_version": disclosure.decision.policy_version,
        "policy_hash": disclosure.policy_hash,
        "decision_ids": list(disclosure.decision_ids),
        "release_format": envelope.release.format.value,
        "response_digest": response_digest(released.model_dump(mode="json")),
        "audit_chain_head": audit_head,
    }
    receipt = signer.sign(body)
    event = audit(receipt_id)
    event_canonical = canonical_event(event)
    tx.insert(
        disclosure,
        receipt,
        now,
        (event.event_id, event_canonical, audit_head, chain_hash(audit_head, event_canonical)),
        audit_at=event.at,
    )
    return released, event


# ------------------------------------------------------------------ memory (test mode)


class MemoryReleaseCommitter:
    """Test-mode committer. One process lock stands in for the database transaction."""

    def __init__(self, signer: ReceiptSigner, audit_log: AuditSink, clock: Clock) -> None:
        self.signer = signer
        self._audit_log = audit_log
        self._clock = clock
        self._lock = threading.Lock()
        self.events: list[tuple[Disclosure, datetime]] = []
        self.receipts: dict[str, Any] = {}
        self._head = GENESIS

    def commit(
        self, disclosure: Disclosure, envelope: ReleaseEnvelope, audit: AuditFactory
    ) -> ReleaseEnvelope:
        committer = self

        class Tx:
            def principal_still_valid(self, ctx: TrustedContext, now: datetime) -> bool:
                return ctx.is_active(now)

            def budget_used(self, ctx: TrustedContext, resource: str) -> int:
                return sum(
                    1
                    for d, _ in committer.events
                    if d.ctx.grant_id == ctx.grant_id
                    and d.ctx.user_id == ctx.user_id
                    and d.resource == resource
                )

            def earlier_cohorts(
                self, ctx: TrustedContext, resource: str, field: str
            ) -> list[frozenset[str]]:
                return [
                    d.members
                    for d, _ in committer.events
                    if d.ctx.tenant_id == ctx.tenant_id
                    and d.resource == resource
                    and d.field == field
                ]

            def predicate_repeats(self, ctx: TrustedContext, disclosure: Disclosure) -> int:
                return sum(
                    1
                    for d, _ in committer.events
                    if d.ctx.tenant_id == ctx.tenant_id  # R36: across the tenant
                    and d.resource == disclosure.resource
                    and d.capability == disclosure.capability
                    and d.operation == disclosure.operation
                    and d.members == disclosure.members
                )

            def audit_head(self) -> str:
                return committer._head

            def insert(
                self,
                disclosure: Disclosure,
                receipt: Any,
                now: datetime,
                audit_row: tuple[str, str, str, str],
                audit_at: datetime | None = None,
            ) -> None:
                staged.append((disclosure, now, receipt, audit_row[3]))

        staged: list[tuple[Disclosure, datetime, Any, str]] = []
        with self._lock:
            released, event = _commit(Tx(), disclosure, envelope, audit, self.signer, self._clock())
            # The audit record is written first; the ledger changes only if that succeeded.
            self._audit_log.record(event)
            for staged_disclosure, at, receipt, head in staged:
                self.events.append((staged_disclosure, at))
                self.receipts[receipt.receipt_id] = receipt
                self._head = head
        return released


# ------------------------------------------------------------------ PostgreSQL (real mode)

_SCOPE_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 1))")
_GRANT_LOCK = text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:grant_id, 2))")
_STILL_VALID = text(
    """
    SELECT 1
    FROM pel.grants AS g
    JOIN pel.users AS u ON u.id = g.user_id AND u.active AND u.tenant_id = :tenant_id
    JOIN pel.tenants AS t ON t.id = u.tenant_id AND t.active
    JOIN pel.clients AS c ON c.client_id = :client_id AND c.tenant_id = :tenant_id
        AND c.revoked_at IS NULL AND c.enrolled
    WHERE g.id = :grant_id AND g.user_id = :user_id AND g.revoked_at IS NULL
      AND (g.client_id IS NULL OR g.client_id = :client_id)
      AND g.issued_at <= :now AND g.expires_at > :now
      AND (
          CAST(:agent_id AS text) IS NULL
          OR EXISTS (
              SELECT 1 FROM pel.agents AS a
              WHERE a.agent_id = CAST(:agent_id AS text) AND a.client_id = :client_id
                AND a.active
          )
      )
    """
)
"""Re-checked inside the release transaction: the grant, its user, tenant, device binding and
(for an agent) the agent must all still be valid now."""
_BUDGET = text(
    "SELECT count(*) FROM pel.disclosure_events "
    "WHERE grant_id = :grant_id AND user_id = :user_id AND resource_id = :resource"
)
_EARLIER = text(
    "SELECT cohort_members FROM pel.disclosure_events "
    "WHERE tenant_id = :tenant_id AND resource_id = :resource AND field = :field"
)
# Owner decision R36 (2026-12-21): the yes/no cap counts across the tenant (the policy unit),
# not per grant, so several people or a fresh grant cannot pool more answers about one group.
_PREDICATES = text(
    "SELECT count(*) FROM pel.disclosure_events WHERE tenant_id = :tenant_id "
    "AND resource_id = :resource AND capability = :capability AND operation = :operation "
    "AND cohort_members = CAST(:members AS text[])"
)
_INSERT_RECEIPT = text(
    "INSERT INTO pel.release_receipts (receipt_id, issued_at, key_id, body_canonical, signature) "
    "VALUES (:receipt_id, :at, :key_id, :body, :signature)"
)
_INSERT_DISCLOSURE = text(
    """
    INSERT INTO pel.disclosure_events (at, tenant_id, user_id, agent_id, client_id, grant_id,
        resource_id, purpose, recipient_profile, capability, operation, field, cohort_size,
        cohort_members, receipt_id)
    VALUES (:at, :tenant_id, :user_id, :agent_id, :client_id, :grant_id, :resource, :purpose,
        :recipient, :capability, :operation, :field, :cohort_size, :members, :receipt_id)
    """
)


class _PostgresTx:
    def __init__(self, db: Connection) -> None:
        self.db = db

    def principal_still_valid(self, ctx: TrustedContext, now: datetime) -> bool:
        self.db.execute(_GRANT_LOCK, {"grant_id": ctx.grant_id})
        row = self.db.execute(
            _STILL_VALID,
            {
                "grant_id": ctx.grant_id,
                "user_id": ctx.user_id,
                "client_id": ctx.client_id,
                "tenant_id": ctx.tenant_id,
                "agent_id": ctx.agent_id,
                "now": now,
            },
        ).first()
        return row is not None and ctx.is_active(now)

    def budget_used(self, ctx: TrustedContext, resource: str) -> int:
        params = {"grant_id": ctx.grant_id, "user_id": ctx.user_id, "resource": resource}
        return int(self.db.execute(_BUDGET, params).scalar_one())

    def earlier_cohorts(
        self, ctx: TrustedContext, resource: str, field: str
    ) -> list[frozenset[str]]:
        rows = self.db.execute(
            _EARLIER, {"tenant_id": ctx.tenant_id, "resource": resource, "field": field}
        ).scalars()
        return [frozenset(members) for members in rows]

    def predicate_repeats(self, ctx: TrustedContext, disclosure: Disclosure) -> int:
        params = {
            "tenant_id": ctx.tenant_id,
            "resource": disclosure.resource,
            "capability": disclosure.capability,
            "operation": disclosure.operation,
            "members": sorted(disclosure.members),
        }
        return int(self.db.execute(_PREDICATES, params).scalar_one())

    def audit_head(self) -> str:
        return locked_head(self.db)

    def insert(
        self,
        disclosure: Disclosure,
        receipt: Any,
        now: datetime,
        audit_row: tuple[str, str, str, str],
        audit_at: datetime | None = None,
    ) -> None:
        ctx = disclosure.ctx
        self.db.execute(
            _INSERT_RECEIPT,
            {
                "receipt_id": receipt.receipt_id,
                "at": now,
                "key_id": receipt.key_id,
                "body": receipt.body_canonical,
                "signature": receipt.signature,
            },
        )
        self.db.execute(
            _INSERT_DISCLOSURE,
            {
                "at": now,
                "tenant_id": ctx.tenant_id,
                "user_id": ctx.user_id,
                "agent_id": ctx.agent_id,
                "client_id": ctx.client_id,
                "grant_id": ctx.grant_id,
                "resource": disclosure.resource,
                "purpose": ctx.purpose,
                "recipient": ctx.recipient_profile.value,
                "capability": disclosure.capability,
                "operation": disclosure.operation,
                "field": disclosure.field,
                "cohort_size": len(disclosure.members),
                "members": sorted(disclosure.members),
                "receipt_id": receipt.receipt_id,
            },
        )
        event_id, body, prev_hash, hash_ = audit_row
        self.db.execute(
            INSERT_AUDIT,
            # The row's time is the event's own, the one inside the chained body (R27).
            {
                "event_id": event_id,
                "at": audit_at or now,
                "body": body,
                "prev_hash": prev_hash,
                "hash": hash_,
            },
        )


class PostgresReleaseCommitter:
    def __init__(self, engine: Engine, signer: ReceiptSigner, clock: Clock) -> None:
        self._engine = engine
        self.signer = signer
        self._clock = clock

    @contextmanager
    def _transaction(self, scope: str) -> Iterator[_PostgresTx]:
        with self._engine.begin() as db:
            db.execute(_SCOPE_LOCK, {"scope": scope})
            yield _PostgresTx(db)

    def commit(
        self, disclosure: Disclosure, envelope: ReleaseEnvelope, audit: AuditFactory
    ) -> ReleaseEnvelope:
        ctx = disclosure.ctx
        scope = f"{ctx.tenant_id}|{disclosure.resource}|{disclosure.field}"
        with self._transaction(scope) as tx:
            released, _ = _commit(tx, disclosure, envelope, audit, self.signer, self._clock())
        return released
