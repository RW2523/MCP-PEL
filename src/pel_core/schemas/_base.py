"""Shared building blocks for every contract model."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, TypeAdapter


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


def contract_json(model: BaseModel) -> Any:
    """The model as plain JSON values with every set in one fixed order.

    ``model_dump(mode="json")`` lists a set in the order Python happens to hold it, which changes
    with every start of the process: the same content would get a different digest each time.
    """
    return _ordered(model.model_dump(mode="python"))


_ANY: TypeAdapter[Any] = TypeAdapter(Any)


def _ordered(value: Any) -> Any:
    if isinstance(value, dict):
        return {_ANY.dump_python(key, mode="json"): _ordered(item) for key, item in value.items()}
    if isinstance(value, set | frozenset):
        return sorted((_ordered(item) for item in value), key=stable_json)
    if isinstance(value, list | tuple):
        return [_ordered(item) for item in value]
    return _ANY.dump_python(value, mode="json")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
