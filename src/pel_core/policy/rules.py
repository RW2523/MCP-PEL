"""A declarative permit rule, mirroring the blueprint's proposed policy shape.

In P1 rules are evaluated by the small engine in ``engine.py``. From P2 they
are compiled to the chosen policy engine (ADR-0005).
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field

from pel_core.schemas import Contract, Identifier, OutputContract, RecipientProfile
from pel_core.schemas.capability import CapabilityName


class PermitRule(Contract):
    """Permits something for principals that match every condition. There are no defaults that
    widen access: a rule that names no resources permits no reads."""

    id: Identifier
    roles: Annotated[frozenset[Identifier], Field(min_length=1)]
    capabilities: Annotated[frozenset[CapabilityName], Field(min_length=1)]
    recipient_profiles: Annotated[frozenset[RecipientProfile], Field(min_length=1)]
    purpose: Identifier | None = None
    """When set, the principal's grant must carry exactly this purpose."""
    require_enrolled_device: bool = True
    resources: frozenset[Identifier] = frozenset()
    operations: frozenset[Identifier] = frozenset()
    output_contract: OutputContract | None = None
