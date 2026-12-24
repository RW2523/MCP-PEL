"""Lineage (F1, ADR-0033): which artifacts, documents and receipts a finished job read or made.

When a job succeeds its request and result are scanned for MCP-PEL's own handles (``art-``,
``doc-``, ``rcpt-`` followed by 32 hex digits): those in the request are its inputs, those in the
result that were not inputs are its outputs. Each becomes an edge with the label the artifact or
document has at that moment. Ids, kinds and labels only: never content, never a person beyond the
tenant the job belongs to.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

HANDLE = re.compile(r"^(art|doc|rcpt)-[0-9a-f]{32}$")
KINDS = {"art": "artifact", "doc": "document", "rcpt": "receipt"}
MAX_EDGES = 64
"""A job records at most this many edges (a workflow or an ask stays well below)."""

_INSERT = text(
    "INSERT INTO pel.lineage_edges (at, tenant_id, job_id, capability, direction, node_kind, "
    "node_id, label) VALUES (:at, :t, :j, :c, :d, :k, :n, :l) ON CONFLICT DO NOTHING"
)
_ARTIFACT_LABEL = text("SELECT label FROM pel.artifacts WHERE id = :n AND tenant_id = :t")
_DOCUMENT_LABEL = text("SELECT label FROM pel.documents WHERE id = :n AND tenant_id = :t")


def handles(value: Any, depth: int = 0) -> Iterator[str]:
    """MCP-PEL handles anywhere in a JSON value (bounded depth)."""
    if depth > 8:
        return
    if isinstance(value, str):
        if HANDLE.fullmatch(value):
            yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from handles(item, depth + 1)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from handles(item, depth + 1)


def edges(request: Any, result: Any) -> list[tuple[str, str]]:
    """(direction, handle) pairs, inputs first, each handle once per direction."""
    inputs = list(dict.fromkeys(handles(request)))
    outputs = [h for h in dict.fromkeys(handles(result)) if h not in inputs]
    found = [("input", h) for h in inputs] + [("output", h) for h in outputs]
    return found[:MAX_EDGES]


def record(
    db: Connection, *, at: datetime, tenant_id: str, job_id: str, capability: str,
    request: Any, result: Any,
) -> int:  # fmt: skip
    """Write a succeeded job's edges inside the caller's transaction. Returns how many."""
    written = 0
    for direction, handle in edges(request, result):
        kind = KINDS[handle.split("-", 1)[0]]
        label = None
        if kind in ("artifact", "document"):
            query = _ARTIFACT_LABEL if kind == "artifact" else _DOCUMENT_LABEL
            label = db.execute(query, {"n": handle, "t": tenant_id}).scalar_one_or_none()
        db.execute(_INSERT, {"at": at, "t": tenant_id, "j": job_id, "c": capability,
                             "d": direction, "k": kind, "n": handle, "l": label})  # fmt: skip
        written += 1
    return written
