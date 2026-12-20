"""The MCP SDK's ``TokenVerifier``, backed by JWT validation and the registry.

A token is admitted at the HTTP layer only if it validates *and* the registry knows the user and
the client. Otherwise the SDK answers 401 before any MCP processing. The verified claims are
carried to the handler inside the SDK's ``AccessToken``; the raw token is never forwarded.
"""

from __future__ import annotations

import anyio
from mcp.server.auth.provider import AccessToken

from pel_core.identity.registry import VERIFIED_CLAIMS_KEY, RegistryIdentityResolver
from pel_core.identity.tokens import JwtVerifier


class RegistryTokenVerifier:
    def __init__(
        self, verifier: JwtVerifier, resolver: RegistryIdentityResolver, resource: str
    ) -> None:
        self._verifier = verifier
        self._resolver = resolver
        self._resource = resource

    async def verify_token(self, token: str) -> AccessToken | None:
        verified = await anyio.to_thread.run_sync(self._verifier.verify, token)
        if verified is None:
            return None
        context = await anyio.to_thread.run_sync(self._resolver.resolve_verified, verified)
        if context is None:
            return None
        return AccessToken(
            token=token,
            client_id=verified.client_id,
            scopes=list(verified.scopes),
            expires_at=int(verified.expires_at.timestamp()),
            subject=verified.subject,
            resource=self._resource,  # the audience JwtVerifier has already required
            claims={VERIFIED_CLAIMS_KEY: verified.to_claims()},
        )
