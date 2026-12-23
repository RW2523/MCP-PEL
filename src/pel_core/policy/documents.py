"""Policy documents: the reviewed, versioned source of every authorization rule (ADR-0005).

One TOML file per document in the policy directory; the file name is the document id. A document
either permits or forbids. Permits are narrow and list every condition; there are no wildcards.
Forbids override permits. Anything that does not validate stops the gateway from starting.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, ValidationError, model_validator

from pel_core.schemas import (
    Contract,
    Identifier,
    OutputContract,
    PolicyCheck,
    ReasonCode,
    RecipientProfile,
    ReleaseFormat,
)
from pel_core.schemas._base import sha256_hex, stable_json
from pel_core.schemas.capability import CapabilityName

DocumentId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")]
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]

_WRITES_ONLY_ALONE = frozenset({PolicyCheck.EFFECT})
"""An effect (write) permit carries no other check: write authority is granted on its own, so
it can be given or withheld independently of execution, reads and releases (stabilization R05).
"""
VIEW_ARTIFACT = "view_artifact"
"""The one action an artifact-access permit may name (P8, the managed viewer)."""
VIEW_HR_RECORDS = "view_hr_records"
"""Individual HR records (owner decision 2026-12-23): only hr_admin, only in the managed viewer,
only under a purpose (a grant), with execution and read checks and nothing else."""
HR_ROLE = "hr_admin"
OPERATOR_ROLE = "pel_operator"
CONSOLE_PREFIX = "console_"
"""Console actions (P8). Admin authority: only the operator role, and nothing else for it."""


class PolicyError(ValueError):
    """The policy set is invalid. The gateway refuses to start."""


class PolicyDocument(Contract):
    id: DocumentId
    version: Annotated[int, Field(ge=1)]
    effect: Literal["permit", "forbid"]
    description: Annotated[str, Field(min_length=1, max_length=300)]
    checks: Annotated[frozenset[PolicyCheck], Field(min_length=1)]

    roles: frozenset[Name] = frozenset()
    """Permit: the principal must hold one of these. Forbid: empty means every principal."""
    capabilities: frozenset[CapabilityName] = frozenset()
    """Permit: the capability must be one of these. Forbid: empty means every capability."""

    # --- permit only ---
    recipient_profiles: frozenset[RecipientProfile] = frozenset()
    purpose: Name | None = None
    require_enrolled_device: bool = True
    resources: frozenset[Identifier] = frozenset()
    operations: frozenset[Name] = frozenset()
    disclosure: OutputContract | None = None

    # --- forbid only ---
    when_device_not_enrolled: bool = False
    agents_only: bool = False
    reason: ReasonCode = ReasonCode.EXPLICIT_DENY

    @model_validator(mode="after")
    def _well_formed(self) -> Self:
        if self.effect == "permit":
            self._check_permit()
        else:
            self._check_forbid()
        return self

    def _check_permit(self) -> None:
        if not (self.roles and self.capabilities and self.recipient_profiles):
            raise ValueError("a permit must name roles, capabilities and recipient_profiles")
        if self.checks & _WRITES_ONLY_ALONE and self.checks != _WRITES_ONLY_ALONE:
            raise ValueError("an effect permit carries no other check")
        if PolicyCheck.EFFECT in self.checks and (self.resources or self.operations):
            raise ValueError("an effect permit names capabilities, not resources or operations")
        if PolicyCheck.ARTIFACT_ACCESS in self.checks and (
            self.checks != {PolicyCheck.ARTIFACT_ACCESS}
            or self.capabilities != {VIEW_ARTIFACT}
            or self.recipient_profiles != {RecipientProfile.MANAGED_VIEWER}
        ):
            # Raw artifact content goes only to a person's managed viewer, never to an MCP host.
            raise ValueError(
                "an artifact-access permit names only view_artifact, for the managed viewer only"
            )
        if VIEW_HR_RECORDS in self.capabilities and (
            self.capabilities != {VIEW_HR_RECORDS}
            or self.recipient_profiles != {RecipientProfile.MANAGED_VIEWER}
            or self.roles != {HR_ROLE}
            or self.purpose is None
            or self.checks != {PolicyCheck.EXECUTION, PolicyCheck.READ}
        ):
            # Records reach a person in the managed viewer, never an MCP host or a model.
            raise ValueError(
                "an HR-records permit names only view_hr_records, for hr_admin in the managed "
                "viewer, under a purpose, with execution and read checks only"
            )
        console = {c for c in self.capabilities if c.startswith(CONSOLE_PREFIX)}
        if console and (console != self.capabilities or self.roles != {OPERATOR_ROLE}):
            raise ValueError("console actions are permitted to the operator role alone")
        if OPERATOR_ROLE in self.roles and (self.roles != {OPERATOR_ROLE} or not console):
            raise ValueError("the operator role holds console actions only, never data authority")
        reads = PolicyCheck.READ in self.checks
        releases = PolicyCheck.RELEASE in self.checks
        if (reads or releases) and not self.resources:
            raise ValueError("a permit for reads or releases must name its resources")
        if reads and not self.operations:
            raise ValueError("a permit for reads must name its operations")
        if releases and self.disclosure is None:
            raise ValueError("a permit for releases must carry a disclosure contract")
        if not releases and self.disclosure is not None:
            raise ValueError("a disclosure contract belongs only to a permit for releases")
        if self.disclosure is not None and ReleaseFormat.FULL_RECORD in self.disclosure.formats:
            raise ValueError("full records cannot be released to an MCP host")
        if self.when_device_not_enrolled or self.agents_only:
            raise ValueError("when_device_not_enrolled and agents_only belong to forbids")
        if self.reason is not ReasonCode.EXPLICIT_DENY:
            raise ValueError("reason belongs to forbids")

    def _check_forbid(self) -> None:
        permit_only = (
            self.recipient_profiles,
            self.purpose,
            self.resources,
            self.operations,
            self.disclosure,
        )
        if any(permit_only) or not self.require_enrolled_device:
            raise ValueError("a forbid takes only roles, capabilities, conditions and a reason")


class PolicySet:
    """A validated, immutable set of documents with a content hash."""

    def __init__(self, documents: tuple[PolicyDocument, ...]) -> None:
        ids = [document.id for document in documents]
        if len(set(ids)) != len(ids):
            raise PolicyError("duplicate policy id")
        if not any(document.effect == "permit" for document in documents):
            raise PolicyError("a policy set with no permit would deny everything; refusing")
        self.documents = tuple(sorted(documents, key=lambda document: document.id))
        self.hash = sha256_hex(
            stable_json([document.model_dump(mode="json") for document in self.documents])
        )
        self.version = f"pv-{self.hash[:16]}"

    def by_id(self, document_id: str) -> PolicyDocument:
        return next(document for document in self.documents if document.id == document_id)


def load_policy_set(directory: Path) -> PolicySet:
    """Load every ``*.toml`` file in ``directory``. Any problem raises PolicyError."""
    if not directory.is_dir():
        raise PolicyError(f"policy directory not found: {directory}")
    documents = []
    for path in sorted(directory.glob("*.toml")):
        try:
            with path.open("rb") as handle:
                raw = tomllib.load(handle)
            document = PolicyDocument.model_validate(raw, strict=False)
        except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
            raise PolicyError(f"invalid policy file {path.name}: {type(error).__name__}") from None
        if document.id != path.stem:
            raise PolicyError(f"policy id does not match file name: {path.name}")
        documents.append(document)
    if not documents:
        raise PolicyError("no policy files found")
    return PolicySet(tuple(documents))
