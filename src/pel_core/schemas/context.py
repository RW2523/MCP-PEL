"""The server-resolved identity of a request.

A TrustedContext is built only by ``pel_core.identity`` from verified
credentials and the server's own registry. It is never built from tool
arguments, prompt text or anything else a caller or a model supplies.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Self

from pydantic import model_validator

from pel_core.schemas._base import Contract, Identifier, UtcDatetime, require_utc


class RecipientProfile(StrEnum):
    """Who physically receives the response bytes."""

    EXTERNAL_SAFE = "external_safe"
    """An unmanaged MCP host. Assume every byte may be forwarded to a cloud model."""

    MANAGED_VIEWER = "managed_viewer"
    """The separately authenticated human-only display channel."""

    LOCAL_PRIVATE = "local_private"
    """A worker or model inside the Spark trust boundary."""


class TrustedContext(Contract):
    user_id: Identifier
    tenant_id: Identifier
    roles: frozenset[Identifier]
    client_id: Identifier
    device_id: Identifier
    device_enrolled: bool
    session_id: Identifier
    recipient_profile: RecipientProfile
    issued_at: UtcDatetime
    expires_at: UtcDatetime
    policy_version: Identifier
    grant_id: Identifier | None = None
    purpose: Identifier | None = None
    """Bound to an approved grant. A request may suggest a purpose; it cannot set one."""
    agent_id: Identifier | None = None
    delegation_parent: Identifier | None = None
    """The sponsoring principal when an agent acts on someone's behalf."""
    sponsor_roles: frozenset[Identifier] = frozenset()
    """The sponsor's roles, from the registry. A delegated agent is permitted something only if
    both it and its sponsor are permitted it: delegation intersects, it never elevates."""
    client_scopes: frozenset[str] | None = None
    """For an application client (ADR-0045): the tool-group scopes the owner allows it
    (``<group>:read`` or ``<group>:write``), from the registry, never from the token. The gateway
    refuses any tool outside them, at discovery and at every call. None for every other client."""

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        if self.expires_at <= self.issued_at:
            raise ValueError("expires_at must be after issued_at")
        if self.delegation_parent is not None and self.agent_id is None:
            raise ValueError("delegation_parent requires agent_id")
        if self.sponsor_roles and self.delegation_parent is None:
            raise ValueError("sponsor_roles requires delegation_parent")
        if (self.purpose is None) != (self.grant_id is None):
            raise ValueError("purpose and grant_id are set together or not at all")
        return self

    def is_active(self, now: datetime) -> bool:
        """True while the context is inside its validity window. ``now`` must be UTC."""
        require_utc(now)
        return self.issued_at <= now < self.expires_at
