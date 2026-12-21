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
    deny_fields: frozenset[FieldName] = frozenset()
    """Fields that may never appear in a release, even if also listed as permitted."""
    minimum_group_size: Annotated[int, Field(ge=1)] | None = None
    max_releases_per_grant: Annotated[int, Field(ge=1)] | None = None
    """Cumulative budget: releases from one resource under one grant. None means no budget,
    which an aggregate contract does not allow."""
    cumulative_disclosure_check: bool = True
    """Compare each release with earlier ones in the ledger (differencing). Required for
    aggregates."""
    max_predicates_per_cohort: Annotated[int, Field(ge=1, le=20)] | None = None
    """Boolean answers about one cohort and operation, across the whole tenant (P6.3; counted per
    tenant since stabilization R36, owner decision, so people or grants cannot pool answers).
    Repeated thresholds narrow a value down (about 17 bisections recover a salary), so a contract
    allowing booleans must cap them."""

    @model_validator(mode="after")
    def _aggregates_need_disclosure_controls(self) -> Self:
        if ReleaseFormat.BOOLEAN in self.formats and self.max_predicates_per_cohort is None:
            raise ValueError(
                "an output contract allowing booleans must set max_predicates_per_cohort"
            )
        if ReleaseFormat.AGGREGATE in self.formats or ReleaseFormat.BOOLEAN in self.formats:
            if self.minimum_group_size is None:
                raise ValueError(
                    "an output contract allowing aggregates must set minimum_group_size"
                )
            if self.max_releases_per_grant is None:
                raise ValueError(
                    "an output contract allowing aggregates must set max_releases_per_grant"
                )
            if not self.cumulative_disclosure_check:
                raise ValueError(
                    "an output contract allowing aggregates must keep cumulative_disclosure_check"
                )
        if self.permitted_fields & self.deny_fields:
            raise ValueError("a field cannot be both permitted and denied")
        return self


class ReleaseInfo(Contract):
    format: ReleaseFormat
    policy_id: Identifier
    receipt_id: Identifier | None = None
    """The signed receipt recorded for this release (P2). Absent only for a capability that
    releases nothing protected, such as the capability listing."""


class ReleaseEnvelope(Contract):
    """The only success shape a capability returns to an MCP host."""

    status: Literal["succeeded"] = "succeeded"
    result: dict[FieldName, ReleaseScalar]
    release: ReleaseInfo
