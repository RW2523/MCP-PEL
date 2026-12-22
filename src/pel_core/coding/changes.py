"""Proposed code changes (E3, ADR-0023): recorded by the coding job, applied only once approved.

The approval is bound to the exact change: its id, repository, base commit, the SHA-256 of the
diff, and the person who asked for it (``change_digest``). Any other diff, base or person is a
different digest, so an approval can never be reused for something else.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from pel_core.clock import Clock
from pel_core.schemas import TrustedContext
from pel_core.schemas._base import sha256_hex, stable_json

CHANGE_TTL = timedelta(days=7)
"""A proposed change, and its diff artifact, last this long."""
_BY_JOB = text(
    "SELECT id, repository, base_commit, diff_sha256, artifact_id, files, added, removed, label, "
    "status, outcome, branch, commit_sha, job_id, apply_job_id, created_at, expires_at "
    "FROM pel.code_changes WHERE job_id = :job"
)
_BY_OWNER = text(
    "SELECT id, repository, base_commit, diff_sha256, artifact_id, files, added, removed, label, "
    "status, outcome, branch, commit_sha, job_id, apply_job_id, created_at, expires_at "
    "FROM pel.code_changes WHERE id = :id AND tenant_id = :tenant AND user_id = :user "
    "AND agent_id IS NOT DISTINCT FROM :agent"
)


@dataclass(frozen=True)
class CodeChange:
    id: str
    repository: str
    base_commit: str
    diff_sha256: str
    artifact_id: str
    files: int
    added: int
    removed: int
    label: str
    status: str
    outcome: str | None
    branch: str | None
    commit_sha: str | None
    job_id: str
    apply_job_id: str | None
    created_at: datetime
    expires_at: datetime


def change_digest(change: CodeChange, ctx: TrustedContext) -> str:
    """What an approval to apply ``change`` is bound to."""
    return str(
        sha256_hex(
            stable_json(
                {
                    "kind": "apply_code_change",
                    "change": change.id,
                    "repository": change.repository,
                    "base": change.base_commit,
                    "diff": change.diff_sha256,
                    "owner": [ctx.tenant_id, ctx.user_id, ctx.agent_id],
                }
            )
        )
    )


def branch_for(change_id: str) -> str:
    return f"pel-coder/{change_id}"


class ChangeStore:
    def __init__(self, engine: Engine, clock: Clock, ttl: timedelta = CHANGE_TTL) -> None:
        self._engine = engine
        self._clock = clock
        self._ttl = ttl

    @staticmethod
    def _owner(ctx: TrustedContext) -> dict[str, Any]:
        return {"tenant": ctx.tenant_id, "user": ctx.user_id, "agent": ctx.agent_id}

    def record(
        self,
        ctx: TrustedContext,
        *,
        job_id: str,
        repository: str,
        base_commit: str,
        diff_sha256: str,
        artifact_id: str,
        files: int,
        added: int,
        removed: int,
        label: str,
    ) -> CodeChange:
        """The job's change; a retried job gets the change it already recorded."""
        now = self._clock()
        with self._engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO pel.code_changes (id, tenant_id, user_id, agent_id, job_id, "
                    "repository, base_commit, diff_sha256, artifact_id, files, added, removed, "
                    "label, created_at, expires_at) VALUES (:id, :tenant, :user, :agent, :job, "
                    ":repository, :base, :diff, :artifact, :files, :added, :removed, :label, "
                    ":now, :until) ON CONFLICT (job_id) DO NOTHING"
                ),
                {
                    **self._owner(ctx),
                    "id": f"chg-{secrets.token_hex(16)}",
                    "job": job_id,
                    "repository": repository,
                    "base": base_commit,
                    "diff": diff_sha256,
                    "artifact": artifact_id,
                    "files": files,
                    "added": added,
                    "removed": removed,
                    "label": label,
                    "now": now,
                    "until": now + self._ttl,
                },
            )
            row = db.execute(_BY_JOB, {"job": job_id}).one()
        return CodeChange(**row._mapping)

    def get(self, ctx: TrustedContext, change_id: str) -> CodeChange | None:
        """The owner's change, or None (someone else's change is indistinguishable from none)."""
        with self._engine.connect() as db:
            row = db.execute(_BY_OWNER, {**self._owner(ctx), "id": change_id}).first()
        return None if row is None else CodeChange(**row._mapping)

    def mark_applied(self, change_id: str, *, branch: str, commit: str, job_id: str) -> bool:
        with self._engine.begin() as db:
            changed = db.execute(
                text(
                    "UPDATE pel.code_changes SET status = 'applied', branch = :branch, "
                    "commit_sha = :commit, apply_job_id = :job, applied_at = :now, outcome = NULL "
                    "WHERE id = :id AND status = 'proposed'"
                ),
                {
                    "id": change_id,
                    "branch": branch,
                    "commit": commit,
                    "job": job_id,
                    "now": self._clock(),
                },
            ).rowcount
        return bool(changed)

    def mark_failed(self, change_id: str, outcome: str, job_id: str) -> None:
        with self._engine.begin() as db:
            db.execute(
                text(
                    "UPDATE pel.code_changes SET status = 'failed', outcome = :outcome, "
                    "apply_job_id = :job WHERE id = :id AND status = 'proposed'"
                ),
                {"id": change_id, "outcome": outcome, "job": job_id},
            )
