"""Server-side identity: from verified token claims to a TrustedContext, via the registry.

The token says who signed in and through which client. Everything else (tenant, roles, device
enrolment, recipient profile, purpose, grant window, delegation) comes from the registry tables,
which the gateway's database role can read but not change.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from mcp.server.auth.provider import AccessToken
from pydantic import ValidationError
from sqlalchemy import Engine, TextClause, text

from pel_core.clock import Clock
from pel_core.identity.tokens import API_SCOPE, VerifiedToken
from pel_core.schemas import RecipientProfile, TrustedContext

_PRINCIPAL = text(
    """
    SELECT u.id, u.tenant_id, u.kind, c.client_id, c.kind AS client_kind, c.device_id,
           c.enrolled, c.recipient_profile
    FROM pel.users AS u
    JOIN pel.tenants AS t ON t.id = u.tenant_id AND t.active
    JOIN pel.clients AS c ON c.client_id = :client_id AND c.tenant_id = u.tenant_id
                         AND c.revoked_at IS NULL
    WHERE u.issuer = :issuer AND u.subject = :subject AND u.active
    """
)
_PRINCIPAL_BY_ID = text(
    """
    SELECT u.id, u.tenant_id, u.kind, c.client_id, c.kind AS client_kind, c.device_id,
           c.enrolled, c.recipient_profile
    FROM pel.users AS u
    JOIN pel.tenants AS t ON t.id = u.tenant_id AND t.active
    JOIN pel.clients AS c ON c.client_id = :client_id AND c.tenant_id = u.tenant_id
                         AND c.revoked_at IS NULL
    WHERE u.id = :user_id AND u.active
    """
)
_ROLES = text("SELECT role FROM pel.user_roles WHERE user_id = :user_id")
_APP_SCOPES = text("SELECT scope FROM pel.application_scopes WHERE client_id = :client_id")
_AGENT = text(
    """
    SELECT a.agent_id, a.sponsor_user_id
    FROM pel.agents AS a
    JOIN pel.users AS s ON s.id = a.sponsor_user_id AND s.active AND s.tenant_id = :tenant_id
    WHERE a.client_id = :client_id AND a.service_user_id = :user_id AND a.active
    """
)
_GRANT = text(
    """
    SELECT id, purpose, expires_at
    FROM pel.grants
    WHERE user_id = :user_id
      AND (client_id IS NULL OR client_id = :client_id)
      AND revoked_at IS NULL AND issued_at <= :now AND expires_at > :now
    ORDER BY expires_at DESC, id
    LIMIT 1
    """
)

_GRANT_BY_ID = text(
    """
    SELECT id, purpose, expires_at
    FROM pel.grants
    WHERE id = :grant_id AND user_id = :user_id
      AND (client_id IS NULL OR client_id = :client_id)
      AND revoked_at IS NULL AND issued_at <= :now AND expires_at > :now
    """
)

VERIFIED_CLAIMS_KEY = "pel_verified"
_logger = logging.getLogger("pel.identity")


class RegistryIdentityResolver:
    def __init__(self, engine: Engine, clock: Clock, policy_version: Callable[[], str]) -> None:
        self._engine = engine
        self._clock = clock
        self._policy_version = policy_version

    def resolve(self, access_token: AccessToken) -> TrustedContext | None:
        claims = (access_token.claims or {}).get(VERIFIED_CLAIMS_KEY)
        if not isinstance(claims, dict):
            return None
        return self.resolve_verified(VerifiedToken.from_claims(claims, tuple(access_token.scopes)))

    def resolve_verified(self, token: VerifiedToken) -> TrustedContext | None:
        """The identity for a verified token, or None if the registry does not admit it."""
        try:
            return self._resolve(token)
        except ValidationError as error:
            # Fail closed, but say which field so an operator can see why. No values are logged.
            fields = sorted({str(e["loc"][0]) for e in error.errors() if e.get("loc")})
            _logger.warning("identity refused: invalid context fields %s", fields)
            return None

    def _resolve(self, token: VerifiedToken) -> TrustedContext | None:
        return self._build(
            _PRINCIPAL,
            {"issuer": token.issuer, "subject": token.subject, "client_id": token.client_id},
            client_id=token.client_id,
            session_id=token.session_id,
            issued_at=token.issued_at,
            expires_at=token.expires_at,
            grant_id=None,
            api_token=API_SCOPE in token.scopes,
        )

    def resolve_job_owner(
        self,
        *,
        user_id: str,
        tenant_id: str,
        agent_id: str | None,
        client_id: str,
        grant_id: str | None,
        job_id: str,
        until: datetime,
    ) -> TrustedContext | None:
        """The job owner's identity as the registry says it is *now* (P3.3).

        Same checks as a sign-in: user and tenant active, client registered for the tenant and not
        revoked, agent delegation intact. If the job was submitted under a grant, that exact grant
        must still be active; it is never swapped for a newer one.
        """
        try:
            ctx = self._build(
                _PRINCIPAL_BY_ID,
                {"user_id": user_id, "client_id": client_id},
                client_id=client_id,
                session_id=f"job-session-{job_id[4:36]}",
                issued_at=self._clock(),
                expires_at=until,
                grant_id=grant_id,
            )
        except ValidationError:
            return None
        if ctx is None or ctx.tenant_id != tenant_id or ctx.agent_id != agent_id:
            return None
        if grant_id is not None and ctx.grant_id != grant_id:
            return None
        return ctx

    def _build(
        self,
        principal_query: TextClause,
        params: dict[str, Any],
        *,
        client_id: str,
        session_id: str,
        issued_at: datetime,
        expires_at: datetime,
        grant_id: str | None,
        api_token: bool | None = None,
    ) -> TrustedContext | None:
        """``api_token``: whether the token was issued for the application API (ADR-0045); None
        when there is no token (a job owner). An application client is accepted only with an API
        token, and an API token only from an application client."""
        now = self._clock()
        with self._engine.connect() as db:
            principal = db.execute(principal_query, params).mappings().first()
            if principal is None:
                return None
            is_agent_client = principal["client_kind"] == "agent"
            if is_agent_client != (principal["kind"] == "service"):
                return None  # a person through an agent client, or a service account on a device
            is_application = principal["client_kind"] == "application"
            if api_token is not None and api_token != is_application:
                return None  # an MCP token from an app, or an API token from anything else
            roles = frozenset(db.execute(_ROLES, {"user_id": principal["id"]}).scalars())
            fields: dict[str, Any] = {}
            if is_application:  # the owner's ceiling for this app; none listed means nothing
                fields["client_scopes"] = frozenset(
                    db.execute(_APP_SCOPES, {"client_id": client_id}).scalars()
                )
            if is_agent_client:
                agent = (
                    db.execute(
                        _AGENT,
                        {
                            "client_id": client_id,
                            "user_id": principal["id"],
                            "tenant_id": principal["tenant_id"],
                        },
                    )
                    .mappings()
                    .first()
                )
                if agent is None:
                    return None
                sponsor_roles = frozenset(
                    db.execute(_ROLES, {"user_id": agent["sponsor_user_id"]}).scalars()
                )
                fields |= {
                    "agent_id": agent["agent_id"],
                    "delegation_parent": agent["sponsor_user_id"],
                    "sponsor_roles": sponsor_roles,
                }
            query, grant_params = (
                (_GRANT_BY_ID, {"grant_id": grant_id, "client_id": client_id})
                if grant_id is not None
                else (_GRANT, {"client_id": client_id})
            )
            grant = (
                db.execute(query, {"user_id": principal["id"], "now": now, **grant_params})
                .mappings()
                .first()
            )
        if grant is not None:
            fields |= {"grant_id": grant["id"], "purpose": grant["purpose"]}
            expires_at = min(expires_at, grant["expires_at"])
        return TrustedContext(
            user_id=principal["id"],
            tenant_id=principal["tenant_id"],
            roles=roles,
            client_id=client_id,
            device_id=principal["device_id"],
            device_enrolled=principal["enrolled"],
            session_id=session_id,
            recipient_profile=RecipientProfile(principal["recipient_profile"]),
            issued_at=issued_at,
            expires_at=expires_at,
            policy_version=self._policy_version(),
            **fields,
        )
