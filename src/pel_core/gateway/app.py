"""The ASGI application, and the test-mode composition root."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.lowlevel import Server
from pydantic import AnyHttpUrl
from starlette.applications import Starlette

from pel_core.audit import AuditLog
from pel_core.clock import Clock, utc_now
from pel_core.gateway.mcp_server import build_mcp_server
from pel_core.gateway.service import GatewayService
from pel_core.guard import ReleaseGuard
from pel_core.identity.dev import DEV_POLICY_VERSION, DevIdentityProvider
from pel_core.policy import StaticPolicyEngine
from pel_core.policy.demo import DEMO_RULES
from pel_core.registry import CapabilityRegistry
from pel_core.registry.builtin import BUILTIN_CAPABILITIES
from pel_core.runtime.aggregate import SyntheticFinanceStore
from pel_core.settings import Settings, require_test_mode
from pel_core.synthetic import generate

LOOPBACK_HOST = "127.0.0.1"
"""P1 binds to loopback only. Reaching it from another machine means an SSH port-forward."""

MCP_PATH = "/mcp"
MAX_REQUEST_BODY_BYTES = 64 * 1024

_NO_ISSUER_YET = AnyHttpUrl("http://issuer.invalid")
"""The SDK's auth settings require an issuer URL. P1 has no authorization server, so this is a
reserved never-resolving name, and no OAuth metadata route is published (ADR-0004)."""


def build_asgi_app(server: Server[Any], verifier: TokenVerifier) -> Starlette:
    """Streamable HTTP, stateless, whole-response JSON, bearer token required.

    Stateless: every request is authenticated and authorized on its own.
    JSON responses: nothing is streamed, so no partial output precedes the release check.
    Host and Origin validation for loopback is switched on by the SDK for this host.
    """
    return server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        host=LOOPBACK_HOST,
        max_request_body_size=MAX_REQUEST_BODY_BYTES,
        auth=AuthSettings(issuer_url=_NO_ISSUER_YET, resource_server_url=None),
        token_verifier=verifier,
    )


@dataclass(frozen=True)
class DevGateway:
    app: Starlette
    identity: DevIdentityProvider
    service: GatewayService
    audit: AuditLog
    store: SyntheticFinanceStore

    def close(self) -> None:
        self.store.close()


def build_dev_gateway(settings: Settings, clock: Clock = utc_now) -> DevGateway:
    """Wire the whole P1 slice over synthetic data. Refuses to run outside test mode."""
    require_test_mode(settings, "the test-mode gateway")
    identity = DevIdentityProvider(settings, clock)
    audit = AuditLog()
    store = SyntheticFinanceStore(settings, generate())
    service = GatewayService(
        registry=CapabilityRegistry(BUILTIN_CAPABILITIES),
        policy=StaticPolicyEngine(DEMO_RULES, policy_version=DEV_POLICY_VERSION, clock=clock),
        store=store,
        release_guard=ReleaseGuard(clock),
        audit=audit,
        clock=clock,
    )
    app = build_asgi_app(build_mcp_server(service, identity), identity)
    return DevGateway(app=app, identity=identity, service=service, audit=audit, store=store)
