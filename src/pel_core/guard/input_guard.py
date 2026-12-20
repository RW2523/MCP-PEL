"""Ingress validation for tool arguments.

Arguments are untrusted. They are size-limited, then parsed into a closed,
non-coercing model. Any failure becomes INVALID_SCHEMA with no detail, so a
validation error can never echo attacker-supplied text back to a model.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from pydantic import ValidationError

from pel_core.errors import PelError
from pel_core.schemas import Contract, ErrorCode, ReasonCode

MAX_ARGUMENT_BYTES = 2048


def _reject() -> PelError:
    return PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)


def parse_arguments[ModelT: Contract](
    model: type[ModelT], arguments: Mapping[str, object] | None
) -> ModelT:
    """Parse ``arguments`` into ``model`` or raise INVALID_SCHEMA."""
    raw = {} if arguments is None else arguments
    if not isinstance(raw, Mapping):
        raise _reject()
    try:
        encoded = json.dumps(raw, allow_nan=False)
    except (TypeError, ValueError):
        raise _reject() from None
    if len(encoded.encode("utf-8")) > MAX_ARGUMENT_BYTES:
        raise _reject()
    try:
        return model.model_validate(dict(raw))
    except ValidationError:
        raise _reject() from None
