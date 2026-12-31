"""Collections: a person's own named groups of documents (ADR-0054).

A collection grants nothing. It holds document ids that its owner could see when they were added;
whoever uses it gets the documents that ``DocumentRegistry.visible`` allows them **now**. A shared
document that is no longer shared, or was deleted, silently stops counting. Collections are never
shared: only their owner (tenant, user, agent) can see, use, change or delete one.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Engine, text

from pel_core.clock import Clock
from pel_core.schemas import TrustedContext

MAX_COLLECTIONS = 50
"""Per person."""
MAX_MEMBERS = 200
"""Documents in one collection."""

_MINE = """
    SELECT c.id, c.name, c.created_at, c.updated_at,
           coalesce(array_agg(m.document_id ORDER BY m.added_at DESC, m.document_id)
                    FILTER (WHERE m.document_id IS NOT NULL), '{}') AS members
    FROM pel.collections c LEFT JOIN pel.collection_documents m ON m.collection_id = c.id
    WHERE c.tenant_id = :t AND c.user_id = :u AND c.agent_id IS NOT DISTINCT FROM :a
"""
_ALL = text(_MINE + " GROUP BY c.id ORDER BY lower(c.name), c.id")
_ONE = text(_MINE + " AND c.id = :id GROUP BY c.id")
_LOCK_OWNER = text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 11))")
_COUNT = text(
    "SELECT count(*) FROM pel.collections WHERE tenant_id = :t AND user_id = :u "
    "AND agent_id IS NOT DISTINCT FROM :a"
)
_NAMED = text(
    "SELECT id FROM pel.collections WHERE tenant_id = :t AND user_id = :u "
    "AND agent_id IS NOT DISTINCT FROM :a AND lower(name) = lower(:name)"
)
_CREATE = text(
    "INSERT INTO pel.collections (id, tenant_id, user_id, agent_id, name, created_at, updated_at) "
    "VALUES (:id, :t, :u, :a, :name, :now, :now)"
)
_ADD = text(
    "INSERT INTO pel.collection_documents (collection_id, document_id, added_at) "
    "VALUES (:id, :document, :now) ON CONFLICT DO NOTHING"
)
_REMOVE = text(
    "DELETE FROM pel.collection_documents WHERE collection_id = :id AND document_id = ANY(:ids)"
)
_MEMBERS = text("SELECT count(*) FROM pel.collection_documents WHERE collection_id = :id")
_TOUCH = text(
    "UPDATE pel.collections SET updated_at = :now, name = coalesce(:name, name) WHERE id = :id"
)
_DELETE = text(
    "DELETE FROM pel.collections WHERE id = :id AND tenant_id = :t AND user_id = :u "
    "AND agent_id IS NOT DISTINCT FROM :a"
)


class CollectionRefused(ValueError):
    """Carries a fixed reason code: ``name_taken``, ``too_many_collections`` or
    ``too_many_documents``."""


@dataclass(frozen=True)
class DocumentCollection:
    id: str
    name: str
    members: tuple[str, ...]
    """Every document added, newest first, whether or not its owner may still see it. Never
    returned or used before it is intersected with what they may see."""
    created_at: datetime
    updated_at: datetime


def _collection(row: Any) -> DocumentCollection:
    return DocumentCollection(row.id, row.name, tuple(row.members), row.created_at, row.updated_at)


class CollectionStore:
    def __init__(self, engine: Engine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    @staticmethod
    def _owner(ctx: TrustedContext) -> dict[str, Any]:
        return {"t": ctx.tenant_id, "u": ctx.user_id, "a": ctx.agent_id}

    def _lock(self, db: Any, ctx: TrustedContext) -> None:
        """One change at a time per person, so the limits and the unique name hold."""
        db.execute(_LOCK_OWNER, {"k": f"{ctx.tenant_id}/{ctx.user_id}/{ctx.agent_id or ''}"})

    def mine(self, ctx: TrustedContext) -> list[DocumentCollection]:
        with self._engine.connect() as db:
            return [_collection(r) for r in db.execute(_ALL, self._owner(ctx))]

    def named_in(self, ctx: TrustedContext, request: str) -> dict[str, str]:
        """This person's own collections whose name stands in ``request``, with their ids (at
        most five): lets them write "my Travel collection" instead of its id."""
        found: dict[str, str] = {}
        for group in self.mine(ctx):
            pattern = rf"(?<!\w){re.escape(group.name)}(?!\w)"
            if len(group.name) > 2 and re.search(pattern, request, re.IGNORECASE):
                found[group.name] = group.id
        longest = sorted(found, key=len, reverse=True)[:5]
        return {name: found[name] for name in longest}

    def get(self, ctx: TrustedContext, collection_id: str) -> DocumentCollection | None:
        with self._engine.connect() as db:
            row = db.execute(_ONE, {**self._owner(ctx), "id": collection_id}).first()
        return None if row is None else _collection(row)

    def create(self, ctx: TrustedContext, name: str, document_ids: Sequence[str]) -> str:
        """``document_ids``: only ones the caller has checked that this person may see."""
        if len(set(document_ids)) > MAX_MEMBERS:
            raise CollectionRefused("too_many_documents")
        collection_id = f"col-{secrets.token_hex(16)}"
        owner = self._owner(ctx)
        now = self._clock()
        with self._engine.begin() as db:
            self._lock(db, ctx)
            if db.execute(_COUNT, owner).scalar_one() >= MAX_COLLECTIONS:
                raise CollectionRefused("too_many_collections")
            if db.execute(_NAMED, {**owner, "name": name}).first() is not None:
                raise CollectionRefused("name_taken")
            db.execute(_CREATE, {**owner, "id": collection_id, "name": name, "now": now})
            for document in dict.fromkeys(document_ids):
                db.execute(_ADD, {"id": collection_id, "document": document, "now": now})
        return collection_id

    def change(
        self, ctx: TrustedContext, collection_id: str, *, name: str | None = None,
        add: Sequence[str] = (), remove: Collection[str] = (),
    ) -> bool:  # fmt: skip
        """Rename, add and remove in one transaction. False when it is not this person's."""
        owner = self._owner(ctx)
        now = self._clock()
        with self._engine.begin() as db:
            self._lock(db, ctx)
            if db.execute(_ONE, {**owner, "id": collection_id}).first() is None:
                return False
            if name is not None:
                taken = db.execute(_NAMED, {**owner, "name": name}).scalar()
                if taken is not None and taken != collection_id:
                    raise CollectionRefused("name_taken")
            if remove:
                db.execute(_REMOVE, {"id": collection_id, "ids": sorted(remove)})
            for document in dict.fromkeys(add):
                db.execute(_ADD, {"id": collection_id, "document": document, "now": now})
            if db.execute(_MEMBERS, {"id": collection_id}).scalar_one() > MAX_MEMBERS:
                raise CollectionRefused("too_many_documents")
            db.execute(_TOUCH, {"id": collection_id, "now": now, "name": name})
        return True

    def delete(self, ctx: TrustedContext, collection_id: str) -> bool:
        """The group only: its documents stay."""
        with self._engine.begin() as db:
            return bool(db.execute(_DELETE, {**self._owner(ctx), "id": collection_id}).rowcount)
