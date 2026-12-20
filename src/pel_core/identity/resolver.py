"""Turning a verified credential into a server-resolved identity."""

from __future__ import annotations

from typing import Protocol

from mcp.server.auth.provider import AccessToken

from pel_core.schemas import TrustedContext


class IdentityResolver(Protocol):
    """Resolves a credential the transport has already verified to the identity the server
    holds for it.

    Implementations look the principal up in server-side state. Nothing in a request body, tool
    argument or header other than the verified credential influences the result.
    """

    def resolve(self, access_token: AccessToken) -> TrustedContext | None:
        """Return the identity for ``access_token``, or None if the server does not know it."""
        ...
