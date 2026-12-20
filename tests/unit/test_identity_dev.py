"""The test identity provider: test mode only, unknown tokens resolve to nothing."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from pel_core.identity.dev import DEV_PRINCIPALS, DevIdentityProvider
from pel_core.settings import MockOnlyFeatureError, PelMode, Settings
from pel_core.synthetic import TENANT_A, TENANT_B


@pytest.fixture
def provider(test_settings: Settings, clock: Any) -> DevIdentityProvider:
    return DevIdentityProvider(test_settings, clock)


def test_refuses_to_load_in_real_mode(clean_env: pytest.MonkeyPatch, clock: Any) -> None:
    with pytest.raises(MockOnlyFeatureError):
        DevIdentityProvider(Settings(), clock)


def test_refuses_to_load_when_not_enabled(clean_env: pytest.MonkeyPatch, clock: Any) -> None:
    with pytest.raises(MockOnlyFeatureError):
        DevIdentityProvider(Settings(mode=PelMode.TEST), clock)


def test_token_resolves_to_the_server_held_identity(provider: DevIdentityProvider) -> None:
    context = provider.resolve_token(provider.issue_token("analyst"))
    assert context is not None
    assert context.user_id == "user-analyst-1"
    assert context.tenant_id == TENANT_A
    assert context.roles == frozenset({"financial_analyst"})
    assert context.purpose == "financial_reporting"
    assert context.device_enrolled is True


def test_principals_cover_both_tenants_and_a_delegated_agent(provider: DevIdentityProvider) -> None:
    other = provider.resolve_token(provider.issue_token("analyst_tenant_b"))
    agent = provider.resolve_token(provider.issue_token("external_agent"))
    assert other is not None
    assert agent is not None
    assert other.tenant_id == TENANT_B
    assert agent.agent_id == "agent-ext-1"
    assert agent.delegation_parent == "user-employee-1"
    assert agent.purpose is None


@pytest.mark.parametrize("token", ["", "wrong", "analyst", "Bearer x", "\x00", "x" * 5000])
def test_unknown_tokens_resolve_to_nothing(provider: DevIdentityProvider, token: str) -> None:
    provider.issue_token("analyst")
    assert provider.resolve_token(token) is None
    assert asyncio.run(provider.verify_token(token)) is None


def test_unknown_principal_cannot_be_issued_a_token(provider: DevIdentityProvider) -> None:
    with pytest.raises(KeyError):
        provider.issue_token("hr_admin")


def test_tokens_are_random_and_not_stored_in_clear(provider: DevIdentityProvider) -> None:
    first = provider.issue_token("analyst")
    second = provider.issue_token("analyst")
    assert first != second
    assert len(first) >= 43
    stored = repr(vars(provider))
    assert first not in stored
    assert second not in stored


def test_each_token_is_its_own_session(provider: DevIdentityProvider) -> None:
    one = provider.resolve_token(provider.issue_token("analyst"))
    two = provider.resolve_token(provider.issue_token("analyst"))
    assert one is not None
    assert two is not None
    assert one.session_id != two.session_id


def test_transport_verification_stops_at_expiry(provider: DevIdentityProvider, clock: Any) -> None:
    token = provider.issue_token("employee")
    verified = asyncio.run(provider.verify_token(token))
    assert verified is not None
    assert verified.subject == "user-employee-1"
    assert verified.scopes == []
    clock.advance(minutes=60)
    assert asyncio.run(provider.verify_token(token)) is None


def test_expired_session_still_resolves_but_is_inactive(
    provider: DevIdentityProvider, clock: Any
) -> None:
    """Resolution reports the identity; every policy check then rejects it as inactive."""
    token = provider.issue_token("analyst")
    clock.advance(hours=2)
    context = provider.resolve_token(token)
    assert context is not None
    assert context.is_active(clock()) is False


def test_no_principal_has_an_admin_role() -> None:
    for principal in DEV_PRINCIPALS.values():
        assert not any("admin" in role for role in principal.roles)
