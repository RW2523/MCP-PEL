"""The durable, hash-chained audit log in PostgreSQL.

``pel_app`` may insert and select audit rows but not update or delete them. Every append takes
one advisory lock, so the chain has exactly one head.
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import Connection, Engine, text

from pel_core.audit.chain import GENESIS, ChainRow, chain_hash
from pel_core.audit.log import AuditEvent
from pel_core.receipts.canonical import canonical_json

AUDIT_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended('mcp-pel/audit-chain', 3))")
AUDIT_HEAD = text("SELECT hash FROM pel.audit_events ORDER BY seq DESC LIMIT 1")
INSERT_AUDIT = text(
    "INSERT INTO pel.audit_events (event_id, at, body_canonical, prev_hash, hash) "
    "VALUES (:event_id, :at, :body, :prev_hash, :hash)"
)
_ALL = text("SELECT seq, body_canonical, prev_hash, hash FROM pel.audit_events ORDER BY seq")
_AFTER = text(
    "SELECT seq, body_canonical, prev_hash, hash FROM pel.audit_events WHERE seq > :after "
    "ORDER BY seq"
)


def canonical_event(event: AuditEvent) -> str:
    return canonical_json(event.model_dump(mode="json", exclude_none=True)).decode("utf-8")


def locked_head(db: Connection) -> str:
    db.execute(AUDIT_LOCK)
    head = db.execute(AUDIT_HEAD).scalar_one_or_none()
    return str(head) if head is not None else GENESIS


def append(db: Connection, event: AuditEvent, body: str, prev_hash: str) -> str:
    digest = chain_hash(prev_hash, body)
    db.execute(
        INSERT_AUDIT,
        {
            "event_id": event.event_id,
            "at": event.at,
            "body": body,
            "prev_hash": prev_hash,
            "hash": digest,
        },
    )
    return digest


class PostgresAuditLog:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, event: AuditEvent) -> None:
        body = canonical_event(event)
        with self._engine.begin() as db:
            append(db, event, body, locked_head(db))


def read_chain(engine: Engine, after_seq: int | None = None) -> Iterator[ChainRow]:
    """The chain in order; with ``after_seq``, only the rows after that one."""
    with engine.connect() as db:
        rows = db.execute(_ALL) if after_seq is None else db.execute(_AFTER, {"after": after_seq})
        for seq, body, prev_hash, hash_ in rows:
            yield ChainRow(seq=seq, body_canonical=body, prev_hash=prev_hash, hash=hash_)
