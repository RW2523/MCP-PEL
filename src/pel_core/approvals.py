"""Approval requests (P6.3), bound to the exact plan digest, scope and expiry.

prepare: a caller asks to run a plan that needs approval → a request is recorded (or the pending
one reused) and the caller gets APPROVAL_REQUIRED with its id.
approve: an operator decides through ``pelctl`` (the gateway's role cannot write decisions).
commit: the caller runs the same plan again → an approved, unexpired, unused request for that
exact digest is consumed by one job, and the gated step re-checks it before it runs, still under
current policy. A different input, owner or template version is a different digest.
"""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Engine, text

from pel_core.clock import Clock
from pel_core.schemas import TrustedContext
from pel_core.schemas._base import sha256_hex, stable_json

APPROVAL_TTL = timedelta(hours=24)


@dataclass(frozen=True)
class ApprovalState:
    usable: str | None
    """An approved, unexpired, unused request for this digest."""
    pending: str | None
    denied: bool


def plan_digest(
    workflow: str, template_digest: str, inputs: Mapping[str, Any], ctx: TrustedContext
) -> str:
    return str(
        sha256_hex(
            stable_json(
                {
                    "workflow": workflow,
                    "template": template_digest,
                    "inputs": dict(inputs),
                    "owner": [ctx.tenant_id, ctx.user_id, ctx.agent_id],
                }
            )
        )
    )


_OWNER = "tenant_id = :tenant AND user_id = :user AND agent_id IS NOT DISTINCT FROM :agent"


class ApprovalStore:
    def __init__(self, engine: Engine, clock: Clock, ttl: timedelta = APPROVAL_TTL) -> None:
        self._engine = engine
        self._clock = clock
        self._ttl = ttl

    @staticmethod
    def _owner(ctx: TrustedContext) -> dict[str, Any]:
        return {"tenant": ctx.tenant_id, "user": ctx.user_id, "agent": ctx.agent_id}

    def state(self, ctx: TrustedContext, digest: str) -> ApprovalState:
        now = self._clock()
        with self._engine.connect() as db:
            rows = db.execute(
                text(
                    f"SELECT id, decision, used_at FROM pel.approvals WHERE {_OWNER} "  # noqa: S608
                    "AND plan_digest = :digest AND expires_at > :now ORDER BY requested_at DESC"
                ),
                {**self._owner(ctx), "digest": digest, "now": now},
            ).all()
        usable = next((r.id for r in rows if r.decision == "approved" and r.used_at is None), None)
        pending = next((r.id for r in rows if r.decision is None), None)
        denied = bool(rows) and rows[0].decision == "denied"
        return ApprovalState(usable, pending, denied)

    def request(self, ctx: TrustedContext, digest: str, scope: Mapping[str, Any]) -> str:
        now = self._clock()
        approval_id = f"apr-{secrets.token_hex(16)}"
        with self._engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO pel.approvals (id, tenant_id, user_id, agent_id, plan_digest, "
                    "scope, requested_at, expires_at) VALUES (:id, :tenant, :user, :agent, "
                    ":digest, CAST(:scope AS jsonb), :now, :until)"
                ),
                {
                    **self._owner(ctx),
                    "id": approval_id,
                    "digest": digest,
                    "scope": stable_json(dict(scope)).decode(),
                    "now": now,
                    "until": now + self._ttl,
                },
            )
        return approval_id

    def consume(self, approval_id: str, ctx: TrustedContext, digest: str, job_id: str) -> bool:
        """Bind an approved request to one job. False if it was used, expired or not approved."""
        with self._engine.begin() as db:
            changed = db.execute(
                text(
                    f"UPDATE pel.approvals SET used_at = :now, used_job_id = :job WHERE id = :id "  # noqa: S608
                    f"AND {_OWNER} AND plan_digest = :digest AND decision = 'approved' "
                    "AND used_at IS NULL AND expires_at > :now"
                ),
                {
                    **self._owner(ctx),
                    "id": approval_id,
                    "digest": digest,
                    "job": job_id,
                    "now": self._clock(),
                },
            ).rowcount
        return bool(changed)

    def valid_for(self, approval_id: str, ctx: TrustedContext, digest: str, job_id: str) -> bool:
        """At the gated step (commit): still approved, unexpired, and bound to this job."""
        with self._engine.connect() as db:
            row = db.execute(
                text(
                    f"SELECT 1 FROM pel.approvals WHERE id = :id AND {_OWNER} "  # noqa: S608
                    "AND plan_digest = :digest AND decision = 'approved' AND used_job_id = :job "
                    "AND expires_at > :now"
                ),
                {
                    **self._owner(ctx),
                    "id": approval_id,
                    "digest": digest,
                    "job": job_id,
                    "now": self._clock(),
                },
            ).first()
        return row is not None
