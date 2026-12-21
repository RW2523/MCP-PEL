"""Hash chaining for the audit log. An edited, inserted or removed row breaks the chain.

Removing the newest rows cannot be detected from the chain alone; each signed receipt records the
chain head it was issued after, which anchors the chain at every release.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass

GENESIS = "0" * 64


def chain_hash(prev_hash: str, body_canonical: str) -> str:
    return hashlib.sha256(
        prev_hash.encode("ascii") + b"\n" + body_canonical.encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class ChainRow:
    seq: int
    body_canonical: str
    prev_hash: str
    hash: str


@dataclass(frozen=True)
class ChainCheck:
    ok: bool
    rows: int
    first_bad_seq: int | None = None
    head: str = GENESIS


def verify_chain(rows: Iterable[ChainRow], *, after: str = GENESIS, counted: int = 0) -> ChainCheck:
    """Verify ``rows`` in order. To continue a chain already verified up to head ``after``
    (``counted`` rows), pass the rows that follow it."""
    expected_prev = after
    count = counted
    for row in rows:
        count += 1
        if (
            row.prev_hash != expected_prev
            or chain_hash(row.prev_hash, row.body_canonical) != row.hash
        ):
            return ChainCheck(False, count, row.seq, expected_prev)
        expected_prev = row.hash
    return ChainCheck(True, count, None, expected_prev)
