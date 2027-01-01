"""A typed capability: the only kind of thing the gateway exposes.

Definitions are authored in this repository and pinned by digest. They are
never supplied by a downstream application or a model.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Self

from pydantic import Field, JsonValue, StringConstraints, model_validator

from pel_core.schemas._base import Contract, contract_json, sha256_hex, stable_json
from pel_core.schemas.release import ReleaseFormat

CapabilityName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{2,63}$")]
SemVer = Annotated[str, StringConstraints(pattern=r"^\d+\.\d+\.\d+$")]


class SideEffectClass(StrEnum):
    NONE = "none"
    """Read-only private computation."""
    PRIVATE_WRITE = "private_write"
    """Creates private artifacts or jobs inside the boundary."""
    EXTERNAL_EFFECT = "external_effect"
    """Sends, commits, deletes or otherwise acts outside the boundary."""
    ADMIN = "admin"
    """Control-plane operation. Never exposed as an ordinary MCP tool."""


def _open_object_schemas(schema: JsonValue, path: str = "$") -> list[str]:
    """Paths of every object schema that does not forbid unknown properties."""
    problems: list[str] = []
    if isinstance(schema, dict):
        if schema.get("type") == "object" and schema.get("additionalProperties") is not False:
            problems.append(path)
        for key, value in schema.items():
            problems.extend(_open_object_schemas(value, f"{path}.{key}"))
    elif isinstance(schema, list):
        for index, item in enumerate(schema):
            problems.extend(_open_object_schemas(item, f"{path}[{index}]"))
    return problems


class CapabilityDefinition(Contract):
    name: CapabilityName
    version: SemVer
    description: Annotated[str, Field(min_length=1, max_length=300)]
    input_schema: dict[str, JsonValue]
    output_schema: dict[str, JsonValue]
    side_effect: SideEffectClass
    release_formats: Annotated[frozenset[ReleaseFormat], Field(min_length=1)]
    destructive: bool = False
    """Removes or stops something the caller had (a delete, a cancel). Shown to MCP hosts as
    ``destructiveHint`` so they can ask before calling (stabilization R07)."""
    open_world: bool = False
    """It reaches beyond the Spark boundary (the egress gateway, ADR-0027): MCP's
    ``openWorldHint``. A hint for hosts only: what may leave is decided by the egress allowlist,
    the effect permit and approvals, never by this flag."""

    @model_validator(mode="after")
    def _destructive_is_a_write(self) -> Self:
        if self.destructive and self.side_effect is SideEffectClass.NONE:
            raise ValueError("a read-only capability cannot be destructive")
        return self

    @model_validator(mode="after")
    def _schemas_are_closed(self) -> Self:
        for label, schema in (("input", self.input_schema), ("output", self.output_schema)):
            if schema.get("type") != "object":
                raise ValueError(f"{label}_schema must describe an object")
            open_paths = _open_object_schemas(schema)
            if open_paths:
                raise ValueError(
                    f"{label}_schema must set additionalProperties to false at: "
                    + ", ".join(open_paths)
                )
        return self

    def digest(self) -> str:
        """SHA-256 over the whole definition, for pinning and change detection."""
        return sha256_hex(stable_json(contract_json(self)))
