"""What a result is allowed to look like when it leaves the private boundary."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from pel_core.schemas._base import Contract, FieldName, Identifier

ReleaseScalar = str | int | float | bool
"""Released results are flat, typed scalars. No nested blobs, no free-form objects."""


class ReleaseFormat(StrEnum):
    """Candidate output forms, least to most disclosing is policy's call, not this order."""

    BOOLEAN = "boolean"
    AGGREGATE = "aggregate"
    FIELD_PROJECTION = "field_projection"
    REDACTED = "redacted"
    SUMMARY = "summary"
    ARTIFACT_REF = "artifact_ref"
    FULL_RECORD = "full_record"


class OutputContract(Contract):
    """The shape of output a policy decision permits. Enforced by the release guard."""

    formats: Annotated[frozenset[ReleaseFormat], Field(min_length=1)]
    permitted_fields: frozenset[FieldName] = frozenset()
    minimum_group_size: Annotated[int, Field(ge=1)] | None = None

    @model_validator(mode="after")
    def _aggregates_need_a_group_floor(self) -> Self:
        if ReleaseFormat.AGGREGATE in self.formats and self.minimum_group_size is None:
            raise ValueError("an output contract allowing aggregates must set minimum_group_size")
        return self


class ReleaseInfo(Contract):
    format: ReleaseFormat
    policy_id: Identifier
    receipt_id: Identifier | None = None
    """Signed receipts arrive in P2; until then this is absent, never faked."""


class ReleaseEnvelope(Contract):
    """The only success shape a capability returns to an MCP host."""

    status: Literal["succeeded"] = "succeeded"
    result: dict[FieldName, ReleaseScalar]
    release: ReleaseInfo
