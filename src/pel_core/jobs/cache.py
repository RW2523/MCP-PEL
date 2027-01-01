"""Policy-scoped execution cache (D1, ADR-0041; owner decision 2026-12-26).

An identical request reuses an earlier result only when everything that could change it, or
who may see it, is the same: the tenant, the person, the agent, the grant, the roles, the
purpose, the recipient profile, the policy version, the models and their routing, and the
tenant's stored data. The key covers all of them; the earlier job must have succeeded within
the capability's reviewed reuse window (``reuse_seconds`` in the pool file).

A hit skips only the computing. It creates a new job for the caller that is already finished;
its result leaves only through ``get_job_result``, which checks the live grant, the caller's
permissions and the declared output schema, as for any job (ADR-0032).
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Connection, text

from pel_core.schemas import TrustedContext

REPO = Path(__file__).resolve().parents[3]
MODEL_FILES = (
    "deploy/model-profiles/*.lock.json",
    "deploy/model-profiles/*.sh",
    "adapters/manifests/*.toml",
    "deploy/inference/backend_measurements.json",
    "deploy/comfyui/templates/*.json",
)
"""What decides which model answers and how: pinned models, profiles, manifests, the measured
backend choice (F2) and the reviewed image and video templates."""

_DATA_EPOCH = text(
    "SELECT"
    " (SELECT count(*) || ':' || coalesce(max(created_at)::text, '') || ':' || count(deleted_at)"
    "  || ':' || coalesce(max(deleted_at)::text, '') FROM pel.documents WHERE tenant_id = :t),"
    " (SELECT count(*) || ':' || coalesce(max(built_at)::text, '') FROM pel.kg_graphs"
    "  WHERE tenant_id = :t),"
    " (SELECT count(*) || ':' || coalesce(max(updated_at)::text, '') FROM pel.collections"
    "  WHERE tenant_id = :t),"
    " (SELECT count(*) || ':' || coalesce(max(created_at)::text, '') || ':' || count(deleted_at)"
    "  || ':' || coalesce(max(deleted_at)::text, '') || ':' || count(quarantined_at)"
    "  FROM pel.artifacts WHERE tenant_id = :t)"
)
"""The tenant's stored data, summarised: any document, graph, collection or
file added, changed, deleted or quarantined changes it (and so every key of the tenant)."""


def model_epoch(
    root: Path = REPO, patterns: Iterable[str] = MODEL_FILES, chosen: Iterable[str] = ()
) -> str:
    """``chosen``: the operator's planner switches (ADR-0059), which change how a model answers
    although no file does."""
    digest = hashlib.sha256()
    for name in chosen:
        digest.update(b"switch\0" + name.encode() + b"\0")
    for pattern in patterns:
        for path in sorted(root.glob(pattern)):
            digest.update(path.relative_to(root).as_posix().encode() + b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


@dataclass(frozen=True)
class ExecutionCache:
    models: str
    """``model_epoch()`` when the gateway started."""

    def key(self, db: Connection, ctx: TrustedContext, capability: str, digest: str) -> str | None:
        """None when this caller's results are never reused (no grant to bind them to)."""
        if ctx.grant_id is None:
            return None
        data = db.execute(_DATA_EPOCH, {"t": ctx.tenant_id}).one()
        parts = (
            "v1", capability, digest, ctx.tenant_id, ctx.user_id, ctx.agent_id or "",
            ctx.delegation_parent or "", ctx.grant_id, ",".join(sorted(ctx.roles)),
            ",".join(sorted(ctx.sponsor_roles)), ctx.purpose or "", ctx.recipient_profile.value,
            ctx.policy_version, self.models, *(str(v) for v in data),
        )  # fmt: skip
        return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()
