"""Canonical JSON for signed records: RFC 8785 (JCS) on a deliberately small domain.

Within this domain the output is byte-identical to RFC 8785, so any conforming JCS
implementation reproduces the signed bytes:

- objects with ASCII string keys (so UTF-16 and code-point key ordering agree);
- strings, booleans, null, lists;
- integers within the IEEE-754 safe range. Floats are refused rather than formatted, because
  number formatting is where JCS implementations most often disagree.
"""

from __future__ import annotations

import json
from typing import Any

MAX_SAFE_INTEGER = 2**53 - 1


class CanonicalFormError(ValueError):
    """The value is outside the domain this canonical form supports."""


def _check(value: Any) -> None:
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise CanonicalFormError("integer outside the safe range")
        return
    if isinstance(value, list):
        for item in value:
            _check(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or not key.isascii():
                raise CanonicalFormError("object keys must be ASCII strings")
            _check(item)
        return
    raise CanonicalFormError(f"unsupported type: {type(value).__name__}")


def canonical_json(value: Any) -> bytes:
    _check(value)
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False
    ).encode("utf-8")
