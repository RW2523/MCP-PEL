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
MAX_TTL = timedelta(days=30)
"""The longest a standing approval may stay valid."""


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


_LOCK = text(
    "SELECT 1 FROM pel.approvals WHERE id = :id AND tenant_id = :tenant AND user_id = :user "
    "AND agent_id IS NOT DISTINCT FROM :agent FOR UPDATE"
)
_BOUND = text(
    "SELECT used_job_id = :job OR EXISTS (SELECT 1 FROM pel.approval_uses u "
    "WHERE u.approval_id = a.id AND u.job_id = :job) FROM pel.approvals a "
    "WHERE id = :id AND tenant_id = :tenant AND user_id = :user "
    "AND agent_id IS NOT DISTINCT FROM :agent AND plan_digest = :digest "
    "AND decision = 'approved' AND expires_at > :now"
)
"""Whether the approval is already bound to this job."""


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
                    f"SELECT id, decision, used_at, max_uses, uses FROM pel.approvals "  # noqa: S608
                    f"WHERE {_OWNER} AND plan_digest = :digest AND expires_at > :now "
                    "ORDER BY requested_at DESC"
                ),
                {**self._owner(ctx), "digest": digest, "now": now},
            ).all()
        usable = next(
            (
                r.id for r in rows
                if r.decision == "approved"
                and (r.used_at is None if r.max_uses == 1 else r.uses < r.max_uses)
            ),
            None,
        )  # fmt: skip
        pending = next((r.id for r in rows if r.decision is None), None)
        denied = bool(rows) and rows[0].decision == "denied"
        return ApprovalState(usable, pending, denied)

    def request(
        self,
        ctx: TrustedContext,
        digest: str,
        scope: Mapping[str, Any],
        *,
        max_uses: int = 1,
        ttl: timedelta | None = None,
    ) -> str:
        """A pending request. ``max_uses`` above 1 makes it standing (E5b, ADR-0027): one
        decision for up to that many runs of this exact plan, until it expires."""
        if not 1 <= max_uses <= 500 or (ttl is not None and not timedelta(0) < ttl <= MAX_TTL):
            raise ValueError("approval uses or lifetime out of range")
        now = self._clock()
        approval_id = f"apr-{secrets.token_hex(16)}"
        with self._engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO pel.approvals (id, tenant_id, user_id, agent_id, plan_digest, "
                    "scope, requested_at, expires_at, max_uses) VALUES (:id, :tenant, :user, "
                    ":agent, :digest, CAST(:scope AS jsonb), :now, :until, :max_uses)"
                ),
                {
                    **self._owner(ctx),
                    "id": approval_id,
                    "digest": digest,
                    "scope": stable_json(dict(scope)).decode(),
                    "now": now,
                    "until": now + (ttl or self._ttl),
                    "max_uses": max_uses,
                },
            )
        return approval_id

    def consume(self, approval_id: str, ctx: TrustedContext, digest: str, job_id: str) -> bool:
        """Bind an approved request to one job (a standing one: one more of its uses). False if
        it was used up, expired or not approved. Binding it to the same job again is True and
        uses nothing: callers that repeat a request share its job."""
        with self._engine.begin() as db:
            which = {**self._owner(ctx), "id": approval_id, "digest": digest, "job": job_id,
                     "now": self._clock()}  # fmt: skip
            # One caller at a time per request. Two statements, so that the second one sees what
            # the caller before this one committed while the first one waited.
            db.execute(_LOCK, which)
            if db.execute(_BOUND, which).scalar():
                return True
            standing = db.execute(
                text(
                    f"UPDATE pel.approvals SET uses = uses + 1 WHERE id = :id AND {_OWNER} "  # noqa: S608
                    "AND plan_digest = :digest AND decision = 'approved' AND max_uses > 1 "
                    "AND uses < max_uses AND expires_at > :now"
                ),
                {**self._owner(ctx), "id": approval_id, "digest": digest, "now": self._clock()},
            ).rowcount
            if standing:
                db.execute(
                    text("INSERT INTO pel.approval_uses (approval_id, job_id, at) "
                         "VALUES (:id, :job, :now)"),
                    {"id": approval_id, "job": job_id, "now": self._clock()},
                )  # fmt: skip
                return True
            changed = db.execute(
                text(
                    f"UPDATE pel.approvals SET used_at = :now, used_job_id = :job WHERE id = :id "  # noqa: S608
                    f"AND {_OWNER} AND plan_digest = :digest AND decision = 'approved' "
                    "AND max_uses = 1 AND used_at IS NULL AND expires_at > :now"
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
                    f"SELECT 1 FROM pel.approvals a WHERE id = :id AND {_OWNER} "  # noqa: S608
                    "AND plan_digest = :digest AND decision = 'approved' AND expires_at > :now "
                    "AND (used_job_id = :job OR EXISTS (SELECT 1 FROM pel.approval_uses u "
                    "WHERE u.approval_id = a.id AND u.job_id = :job))"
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
