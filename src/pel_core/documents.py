"""The document registry (P5.3): who may search which document. PostgreSQL is the authority.

A document belongs to its owner (tenant, user, agent). The owner may share it with roles they
hold themselves, inside their own tenant. Deleted documents are never visible. The vector store is
filtered by ``visible`` and every hit is re-checked against it.
"""

from __future__ import annotations

import secrets
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, Engine, and_, insert, or_, select, text, update

from pel_core.clock import Clock
from pel_core.db.tables import documents
from pel_core.schemas import TrustedContext

EXCERPT_LABELS = frozenset({"L0", "L1", "L2"})
"""Labels whose text may be excerpted to an external host. Higher labels are cited by id only."""
CHUNK_CHARS = 800
CHUNK_OVERLAP = 100
MAX_CHUNKS = 256
_LEAVE_COLLECTIONS = text("DELETE FROM pel.collection_documents WHERE document_id = :d")
_DROP_PASSAGES = text("DELETE FROM pel.document_passages WHERE document_id = :d AND tenant_id = :t")


class DocumentRefused(ValueError):
    """Carries a fixed reason code."""


@dataclass(frozen=True)
class VisibleDocument:
    id: str
    label: str
    owned: bool
    chunk_count: int
    shared_roles: tuple[str, ...]
    artifact_id: str = ""
    """The stored artifact it was indexed from (the knowledge graph reads it again, W3)."""
    created_at: datetime | None = None


def chunk_text(text: str) -> list[str]:
    """Paragraph-aware chunks of at most CHUNK_CHARS with a small overlap."""
    paragraphs = [p.strip() for p in text.replace("\r\n", "\n").split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        while len(paragraph) > CHUNK_CHARS:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(paragraph[:CHUNK_CHARS])
            paragraph = paragraph[CHUNK_CHARS - CHUNK_OVERLAP :]
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) <= CHUNK_CHARS:
            current = candidate
        else:
            chunks.append(current)
            current = paragraph
    if current:
        chunks.append(current)
    if len(chunks) > MAX_CHUNKS:
        raise DocumentRefused("document_too_large")
    return chunks


class DocumentRegistry:
    def __init__(self, engine: Engine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    @staticmethod
    def _owner(ctx: TrustedContext) -> ColumnElement[bool]:
        return and_(
            documents.c.tenant_id == ctx.tenant_id,
            documents.c.user_id == ctx.user_id,
            documents.c.agent_id.is_not_distinct_from(ctx.agent_id),
        )

    def register(
        self,
        ctx: TrustedContext,
        *,
        artifact_id: str,
        label: str,
        shared_roles: Collection[str],
        embedding_model: str,
    ) -> str:
        if not set(shared_roles) <= set(ctx.roles):
            raise DocumentRefused("share_outside_own_roles")
        document_id = f"doc-{secrets.token_hex(16)}"
        with self._engine.begin() as db:
            db.execute(
                insert(documents).values(
                    id=document_id,
                    tenant_id=ctx.tenant_id,
                    user_id=ctx.user_id,
                    agent_id=ctx.agent_id,
                    artifact_id=artifact_id,
                    label=label,
                    shared_roles=sorted(set(shared_roles)),
                    chunk_count=0,
                    embedding_model=embedding_model,
                    created_at=self._clock(),
                )
            )
        return document_id

    def set_chunks(self, document_id: str, count: int) -> None:
        with self._engine.begin() as db:
            db.execute(
                update(documents).where(documents.c.id == document_id).values(chunk_count=count)
            )

    def visible(self, ctx: TrustedContext) -> dict[str, VisibleDocument]:
        """Documents this context may search, as the registry says now."""
        shared = and_(
            documents.c.tenant_id == ctx.tenant_id,
            documents.c.shared_roles.overlap(sorted(ctx.roles)),
        )
        statement = select(documents).where(
            documents.c.deleted_at.is_(None),
            or_(self._owner(ctx), shared) if ctx.roles else self._owner(ctx),
        )
        with self._engine.connect() as db:
            rows = db.execute(statement).mappings().all()
        owner = (ctx.tenant_id, ctx.user_id, ctx.agent_id)
        return {
            row["id"]: VisibleDocument(
                id=row["id"],
                label=row["label"],
                owned=(row["tenant_id"], row["user_id"], row["agent_id"]) == owner,
                chunk_count=row["chunk_count"],
                shared_roles=tuple(row["shared_roles"]),
                artifact_id=row["artifact_id"],
                created_at=row["created_at"],
            )
            for row in rows
        }

    def delete(self, ctx: TrustedContext, document_id: str) -> bool:
        """Owner only. Returns False for a document that is not the caller's (or is gone)."""
        with self._engine.begin() as db:
            changed = db.execute(
                update(documents)
                .where(
                    documents.c.id == document_id,
                    documents.c.deleted_at.is_(None),
                    self._owner(ctx),
                )
                .values(deleted_at=self._clock())
            ).rowcount
            if changed:
                # In the same transaction: its text for keyword search (ADR-0055), and its place in
                # everyone's collections (ADR-0054), which nobody could free afterwards.
                db.execute(_DROP_PASSAGES, {"d": document_id, "t": ctx.tenant_id})
                db.execute(_LEAVE_COLLECTIONS, {"d": document_id})
        return bool(changed)
