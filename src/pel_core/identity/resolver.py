"""Turning a verified credential into a server-resolved identity."""

from __future__ import annotations

from typing import Protocol

from pel_core.schemas import TrustedContext


class IdentityResolver(Protocol):
    """Resolves a bearer credential to the identity the server holds for it.

    Implementations look the credential up in server-side state. Nothing in a
    request body, tool argument or header other than the credential itself
    influences the result.
    """

    def resolve(self, bearer: str) -> TrustedContext | None:
        """Return the identity for ``bearer``, or None if it is unknown."""
        ...
