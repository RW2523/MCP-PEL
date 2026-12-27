"""AP1 (ADR-0045) against the real stack: Keycloak tokens for the synthetic application
``pel-app-test``, the PostgreSQL registry and the real-mode gateway service.

An application's tokens carry the API audience and scope only, so MCP refuses them, and the API
verifier refuses MCP tokens. The registry gives the application the scopes the owner allowed;
the gateway lets it see and run only those tool groups, and changes and revocation apply on the
next request."""

from __future__ import annotations

import base64
import dataclasses
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.applications import revoke_app, set_app_scopes
from pel_core.catalog import tool_scopes
from pel_core.cli import TEST_APP_SCOPES
from pel_core.clock import utc_now
from pel_core.errors import PelError
from pel_core.identity.jwks import IssuerKeys
from pel_core.identity.registry import RegistryIdentityResolver
from pel_core.identity.tokens import API_SCOPE, JwtVerifier, VerifiedToken
from pel_core.schemas import ErrorCode, ReasonCode, TrustedContext
from pel_core.scopes import required_scope
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens

pytestmark = pytest.mark.services
APP = "pel-app-test"


@pytest.fixture
def verifier(real_settings: Settings) -> JwtVerifier:
    keys = IssuerKeys(str(real_settings.issuer_keys_url or real_settings.issuer_url).rstrip("/"))
    assert keys.refresh() >= 1
    return JwtVerifier(issuer=str(real_settings.issuer_url).rstrip("/"),
                       audience=real_settings.api_resource_url, keys=keys, clock=utc_now,
                       required_scope=API_SCOPE)  # fmt: skip


@pytest.fixture
def resolver(app_engine: Engine, live_real: LiveReal) -> RegistryIdentityResolver:
    return RegistryIdentityResolver(app_engine, utc_now, lambda: live_real.gateway.policies.version)


@pytest.fixture
def seeded_scopes(migrator: Engine) -> Iterator[None]:
    """Whatever a test changes, the app goes back to its seeded scopes, live."""
    yield
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.clients SET revoked_at = NULL WHERE client_id = :c"),
                   {"c": APP})  # fmt: skip
    set_app_scopes(migrator, APP, TEST_APP_SCOPES)


def app_context(
    tokens: Tokens, verifier: JwtVerifier, resolver: RegistryIdentityResolver, user: str
) -> TrustedContext | None:
    verified = verifier.verify(tokens.password(APP, user))
    assert verified is not None
    return resolver.resolve_verified(verified)


def test_app_tokens_and_mcp_tokens_are_never_accepted_in_each_others_place(
    live_real: LiveReal, tokens: Tokens, verifier: JwtVerifier
) -> None:
    app_token = tokens.password(APP, "employee-a")
    listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    assert live_real.post(listing, app_token).status_code == 401  # MCP refuses the API audience
    mcp_token = tokens.password("pel-test-runner", "employee-a")
    assert verifier.verify(mcp_token) is None  # the API refuses the MCP audience
    verified = verifier.verify(app_token)
    assert verified is not None
    assert API_SCOPE in verified.scopes
    assert "mcp-pel" not in verified.scopes


def test_the_registry_gives_the_app_its_scopes_and_refuses_crossed_tokens(
    tokens: Tokens, verifier: JwtVerifier, resolver: RegistryIdentityResolver
) -> None:
    ctx = app_context(tokens, verifier, resolver, "employee-a")
    assert ctx is not None
    assert (ctx.client_id, ctx.device_id) == (APP, "app-test")
    assert ctx.client_scopes == frozenset(TEST_APP_SCOPES)
    verified = verifier.verify(tokens.password(APP, "employee-a"))
    assert verified is not None
    without_api = dataclasses.replace(verified, scopes=("mcp-pel",))
    assert resolver.resolve_verified(without_api) is None  # an app client only with an API token
    as_device = dataclasses.replace(verified, client_id="pel-test-runner")
    assert resolver.resolve_verified(as_device) is None  # an API token only from an app client
    assert isinstance(verified, VerifiedToken)


def test_the_app_sees_and_runs_only_its_scopes_and_changes_apply_at_once(
    live_real: LiveReal, tokens: Tokens, verifier: JwtVerifier,
    resolver: RegistryIdentityResolver, migrator: Engine, seeded_scopes: None,
) -> None:  # fmt: skip
    service = live_real.gateway.service
    groups = tool_scopes()
    ctx = app_context(tokens, verifier, resolver, "employee-a")
    assert ctx is not None
    visible = service.visible_capabilities(ctx)
    assert visible
    assert all(required_scope(d, groups[d.name]) in TEST_APP_SCOPES for d in visible)
    assert "list_artifacts" in {d.name for d in visible}
    assert "store_artifact" not in {d.name for d in visible}
    service.call(ctx, "list_artifacts", {})
    upload = {"media_type": "text/plain", "label": "L2",
              "content_base64": base64.b64encode(b"Synthetic AP1 note.").decode()}  # fmt: skip
    with pytest.raises(PelError) as refused:
        service.call(ctx, "store_artifact", upload)
    assert (refused.value.code, refused.value.reason) == (
        ErrorCode.POLICY_DENIED, ReasonCode.OUTSIDE_CLIENT_SCOPE)  # fmt: skip

    set_app_scopes(migrator, APP, (*TEST_APP_SCOPES, "private_files:write"))
    wider = app_context(tokens, verifier, resolver, "employee-a")
    assert wider is not None
    stored: dict[str, Any] = service.call(wider, "store_artifact", upload)
    service.call(wider, "delete_artifact", {"artifact_id": stored["artifact_id"]})

    set_app_scopes(migrator, APP, ())
    none = app_context(tokens, verifier, resolver, "employee-a")
    assert none is not None
    assert service.visible_capabilities(none) == ()  # no scopes: it can use nothing


def test_a_revoked_app_resolves_to_nobody_and_its_jobs_owner_too(
    tokens: Tokens, verifier: JwtVerifier, resolver: RegistryIdentityResolver,
    migrator: Engine, seeded_scopes: None,
) -> None:  # fmt: skip
    ctx = app_context(tokens, verifier, resolver, "employee-a")
    assert ctx is not None
    owner = resolver.resolve_job_owner(
        user_id=ctx.user_id, tenant_id=ctx.tenant_id, agent_id=None, client_id=APP,
        grant_id=None, job_id="job-" + "0" * 32, until=ctx.expires_at,
    )  # fmt: skip
    assert owner is not None
    assert owner.client_scopes == frozenset(TEST_APP_SCOPES)  # a job keeps the app's ceiling
    assert revoke_app(migrator, APP)
    assert app_context(tokens, verifier, resolver, "employee-a") is None
    assert resolver.resolve_job_owner(
        user_id=ctx.user_id, tenant_id=ctx.tenant_id, agent_id=None, client_id=APP,
        grant_id=None, job_id="job-" + "0" * 32, until=ctx.expires_at,
    ) is None  # fmt: skip
