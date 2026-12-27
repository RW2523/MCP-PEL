"""Access-token validation for the MCP gateway (ADR-0004).

A token is accepted only if every one of these holds; any doubt is a rejection:

- it is a compact JWS no longer than 8 KiB, signed with RS256 by a signing key the issuer
  publishes, and its header names no key by URL or inline value;
- ``iss`` is exactly the configured issuer and ``aud`` contains this gateway's resource URI;
- ``typ`` is ``Bearer`` (so an ID token or refresh token is refused) and ``scope`` includes
  the gateway scope;
- ``iat``, ``exp`` and (when present) ``nbf`` are consistent with the injected clock, and the
  token's lifetime is at most 15 minutes;
- ``sub``, ``azp`` and ``jti`` are present.

Signature checking uses PyJWT. Time checks use the injected clock rather than PyJWT's, so that
expiry is testable and agrees with every other time check in the gateway.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

from pel_core.clock import Clock

MAX_TOKEN_BYTES = 8192
MAX_LIFETIME = timedelta(minutes=15)
LEEWAY = timedelta(seconds=5)
GATEWAY_SCOPE = "mcp-pel"
API_SCOPE = "pel-api"
"""The application API's scope (ADR-0045): its tokens carry it, MCP tokens never do."""
_FORBIDDEN_HEADERS = frozenset({"jku", "jwk", "x5u", "x5c", "crit"})


def opaque_session_id(issuer: str, session: str) -> str:
    """A stable, identifier-safe stand-in for the issuer's session id.

    Keycloak session ids are base64url and may start with ``-`` or ``_``; they are also the
    issuer's internal handle. Neither belongs in audit records or receipts.
    """
    digest = hashlib.sha256(f"{issuer}|{session}".encode()).hexdigest()
    return f"sess-{digest[:32]}"


class SigningKeys(Protocol):
    def signing_key(self, kid: str) -> RSAPublicKey | None:
        """The issuer's current RS256 signing key with this id, or None."""
        ...


@dataclass(frozen=True)
class VerifiedToken:
    """The claims of a token that passed every check. Contains no secret."""

    issuer: str
    subject: str
    client_id: str
    session_id: str
    token_id: str
    scopes: tuple[str, ...]
    issued_at: datetime
    expires_at: datetime

    def to_claims(self) -> dict[str, Any]:
        return {
            "iss": self.issuer,
            "sub": self.subject,
            "azp": self.client_id,
            "sid": self.session_id,
            "jti": self.token_id,
            "iat": int(self.issued_at.timestamp()),
            "exp": int(self.expires_at.timestamp()),
        }

    @classmethod
    def from_claims(cls, claims: dict[str, Any], scopes: tuple[str, ...]) -> VerifiedToken:
        return cls(
            issuer=str(claims["iss"]),
            subject=str(claims["sub"]),
            client_id=str(claims["azp"]),
            session_id=str(claims["sid"]),
            token_id=str(claims["jti"]),
            scopes=scopes,
            issued_at=datetime.fromtimestamp(int(claims["iat"]), UTC),
            expires_at=datetime.fromtimestamp(int(claims["exp"]), UTC),
        )


class JwtVerifier:
    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        keys: SigningKeys,
        clock: Clock,
        required_scope: str = GATEWAY_SCOPE,
    ) -> None:
        """``required_scope``: the gateway's by default; the console and the viewer each require
        their own (P8), so a token for one is never accepted by another."""
        self._issuer = issuer
        self._audience = audience
        self._required_scope = required_scope
        self._keys = keys
        self._clock = clock

    def verify(self, token: str) -> VerifiedToken | None:
        """Return the verified claims, or None. Never raises and never logs the token."""
        try:
            return self._verify(token)
        except Exception:
            return None

    def _verify(self, token: str) -> VerifiedToken | None:
        if not token or len(token.encode("utf-8")) > MAX_TOKEN_BYTES or token.count(".") != 2:
            return None
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or _FORBIDDEN_HEADERS & set(header):
            return None
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            return None
        key = self._keys.signing_key(kid)
        if key is None:
            return None
        claims: dict[str, Any] = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=self._audience,
            issuer=self._issuer,
            options={
                "verify_exp": False,
                "verify_nbf": False,
                "verify_iat": False,
                "require": ["iss", "sub", "aud", "exp", "iat", "azp", "jti", "typ"],
            },
        )
        if claims.get("typ") != "Bearer":
            return None
        scopes = tuple(str(claims.get("scope", "")).split())
        if self._required_scope not in scopes:
            return None
        if not all(isinstance(claims[name], int) for name in ("iat", "exp")):
            return None
        issued = datetime.fromtimestamp(claims["iat"], UTC)
        expires = datetime.fromtimestamp(claims["exp"], UTC)
        now = self._clock()
        if issued > now + LEEWAY or now >= expires or expires - issued > MAX_LIFETIME:
            return None
        not_before = claims.get("nbf")
        if not_before is not None and (
            not isinstance(not_before, int)
            or datetime.fromtimestamp(not_before, UTC) > now + LEEWAY
        ):
            return None
        for name in ("sub", "azp", "jti"):
            if not isinstance(claims[name], str) or not claims[name]:
                return None
        session = str(claims.get("sid") or claims["jti"])
        return VerifiedToken(
            issuer=claims["iss"],
            subject=claims["sub"],
            client_id=claims["azp"],
            session_id=opaque_session_id(claims["iss"], session),
            token_id=claims["jti"],
            scopes=scopes,
            issued_at=issued,
            expires_at=expires,
        )
