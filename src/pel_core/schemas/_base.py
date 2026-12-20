"""Shared building blocks for every contract model."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints


class Contract(BaseModel):
    """Base for all contracts: immutable, closed, and without type coercion.

    ``extra="forbid"`` is a security property, not a style choice: an unknown
    field is rejected instead of being silently carried along.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


def require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("timestamp must be timezone-aware UTC")
    return value


UtcDatetime = Annotated[datetime, AfterValidator(require_utc)]
"""A timezone-aware datetime with zero offset. Naive or local times are rejected."""

Identifier = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"),
]
"""An opaque server-side identifier. No whitespace, slashes or path syntax."""

FieldName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
"""A structured-data field name."""


def stable_json(value: Any) -> bytes:
    """Deterministic JSON bytes for hashing: sorted keys, no whitespace, no NaN.

    This is enough for digests of our own schemas and fixtures. Signed receipts
    (P2) use a standard canonicalisation scheme instead; see ADR-0007.
    """
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
