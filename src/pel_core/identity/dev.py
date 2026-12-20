"""Test-mode identity: fixed synthetic principals with throwaway tokens.

This stands in for a real identity provider during P1 only. It refuses to load
outside test mode. Tokens are random, generated per process, held only as
SHA-256 digests, and never logged.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType

from mcp.server.auth.provider import AccessToken

from pel_core.clock import Clock
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.settings import MockOnlyFeatureError, Settings, require_test_mode
from pel_core.synthetic import TENANT_A, TENANT_B

DEV_POLICY_VERSION = "dev-policy-1"
DEV_SESSION_MINUTES = 60


@dataclass(frozen=True)
class DevPrincipal:
    """A synthetic principal as the server knows it."""

    key: str
    user_id: str
    tenant_id: str
    roles: frozenset[str]
    device_id: str
    device_enrolled: bool = True
    grant_id: str | None = None
    purpose: str | None = None
    agent_id: str | None = None
    delegation_parent: str | None = None
    sponsor_roles: frozenset[str] = frozenset()
    recipient_profile: RecipientProfile = RecipientProfile.EXTERNAL_SAFE


_PRINCIPALS = (
    DevPrincipal(
        key="analyst",
        user_id="user-analyst-1",
        tenant_id=TENANT_A,
        roles=frozenset({"financial_analyst"}),
        device_id="device-dev-1",
        grant_id="grant-fin-0001",
        purpose="financial_reporting",
    ),
    DevPrincipal(
        key="analyst_tenant_b",
        user_id="user-analyst-2",
        tenant_id=TENANT_B,
        roles=frozenset({"financial_analyst"}),
        device_id="device-dev-2",
        grant_id="grant-fin-0002",
        purpose="financial_reporting",
    ),
    DevPrincipal(
        key="analyst_unenrolled_device",
        user_id="user-analyst-3",
        tenant_id=TENANT_A,
        roles=frozenset({"financial_analyst"}),
        device_id="device-dev-3",
        device_enrolled=False,
        grant_id="grant-fin-0003",
        purpose="financial_reporting",
    ),
    DevPrincipal(
        key="employee",
        user_id="user-employee-1",
        tenant_id=TENANT_A,
        roles=frozenset({"employee"}),
        device_id="device-dev-4",
    ),
    DevPrincipal(
        key="external_agent",
        user_id="svc-external-agent-1",
        tenant_id=TENANT_A,
        roles=frozenset({"external_agent"}),
        device_id="device-dev-5",
        agent_id="agent-ext-1",
        delegation_parent="user-employee-1",
        sponsor_roles=frozenset({"employee"}),
    ),
)

DEV_PRINCIPALS = MappingProxyType({principal.key: principal for principal in _PRINCIPALS})


@dataclass(frozen=True)
class _Session:
    principal: DevPrincipal
    session_id: str
    issued_at: datetime
    expires_at: datetime


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class DevIdentityProvider:
    """Issues, verifies and resolves test tokens. Test mode only.

    Implements the MCP SDK's ``TokenVerifier`` protocol for the transport and
    this project's ``IdentityResolver`` for the gateway.
    """

    def __init__(
        self,
        settings: Settings,
        clock: Clock,
        *,
        policy_version: str = DEV_POLICY_VERSION,
        session_length: timedelta = timedelta(minutes=DEV_SESSION_MINUTES),
    ) -> None:
        require_test_mode(settings, "the test identity provider")
        if not settings.enable_test_identity:
            raise MockOnlyFeatureError("the test identity provider is not enabled")
        self._clock = clock
        self._policy_version = policy_version
        self._session_length = session_length
        self._sessions: dict[str, _Session] = {}

    def issue_token(self, principal_key: str) -> str:
        """Create a session for a known principal and return its bearer token."""
        principal = DEV_PRINCIPALS[principal_key]
        token = secrets.token_urlsafe(32)
        now = self._clock()
        self._sessions[_digest(token)] = _Session(
            principal=principal,
            session_id=f"session-{secrets.token_hex(8)}",
            issued_at=now,
            expires_at=now + self._session_length,
        )
        return token

    def _lookup(self, bearer: str) -> _Session | None:
        candidate = _digest(bearer)
        found: _Session | None = None
        for stored, session in self._sessions.items():
            if hmac.compare_digest(stored, candidate):
                found = session
        return found

    async def verify_token(self, token: str) -> AccessToken | None:
        session = self._lookup(token)
        if session is None or not (session.issued_at <= self._clock() < session.expires_at):
            return None
        return AccessToken(
            token=token,
            client_id="client-dev-host",
            scopes=[],
            expires_at=int(session.expires_at.timestamp()),
            subject=session.principal.user_id,
        )

    def resolve(self, access_token: AccessToken) -> TrustedContext | None:
        return self.resolve_token(access_token.token)

    def resolve_token(self, bearer: str) -> TrustedContext | None:
        """Resolve a raw test token. Used by the transport adapter and by tests."""
        session = self._lookup(bearer)
        if session is None:
            return None
        principal = session.principal
        return TrustedContext(
            user_id=principal.user_id,
            tenant_id=principal.tenant_id,
            roles=principal.roles,
            client_id="client-dev-host",
            device_id=principal.device_id,
            device_enrolled=principal.device_enrolled,
            session_id=session.session_id,
            recipient_profile=principal.recipient_profile,
            issued_at=session.issued_at,
            expires_at=session.expires_at,
            policy_version=self._policy_version,
            grant_id=principal.grant_id,
            purpose=principal.purpose,
            agent_id=principal.agent_id,
            delegation_parent=principal.delegation_parent,
            sponsor_roles=principal.sponsor_roles,
        )
