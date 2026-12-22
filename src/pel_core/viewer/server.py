"""Build the managed viewer for the gateway (P8): its own client, audience, scope and cookie."""

from __future__ import annotations

from pathlib import Path

from pel_core.artifacts import ArtifactStore
from pel_core.audit.log import AuditSink
from pel_core.clock import Clock
from pel_core.identity.jwks import IssuerKeys
from pel_core.identity.tokens import JwtVerifier
from pel_core.policy import CedarPolicyEngine
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.viewer.app import SESSION_COOKIE, STATE_COOKIE, Viewer
from pel_core.vision.live import LiveFrames
from pel_core.web.session import OidcClient, Resolver, SessionStore, Transport
from pel_core.web.signin import SignIn

CLIENT_ID = "pel-viewer"
STATIC_DIR = Path(__file__).resolve().parents[3] / "console" / "dist"


def build_viewer(
    settings: Settings,
    clock: Clock,
    *,
    keys: IssuerKeys,
    resolver: Resolver,
    policy: CedarPolicyEngine,
    artifacts: ArtifactStore,
    audit: AuditSink,
    client_id: str = CLIENT_ID,
    oidc_transport: Transport | None = None,
    static_dir: Path | None = STATIC_DIR,
    frames: LiveFrames | None = None,
) -> Viewer:
    base = f"http://127.0.0.1:{settings.port}/viewer"
    issuer = str(settings.issuer_url).rstrip("/")
    internal = str(settings.issuer_keys_url or settings.issuer_url).rstrip("/")
    oidc = OidcClient(
        client_id=client_id,
        client_secret=read_secret(settings.secrets_dir, f"oidc-{client_id}"),  # this client's
        authorization_endpoint=f"{issuer}/protocol/openid-connect/auth",
        token_endpoint=f"{internal}/protocol/openid-connect/token",
        redirect_uri=f"{base}/auth/callback",
        scope=CLIENT_ID,
        transport=oidc_transport,
    )
    verifier = JwtVerifier(
        issuer=issuer, audience=CLIENT_ID, keys=keys, clock=clock, required_scope=CLIENT_ID
    )
    signin = SignIn(
        sessions=SessionStore(oidc, verifier, resolver),
        session_cookie=SESSION_COOKIE,
        state_cookie=STATE_COOKIE,
        prefix="/viewer",
        origin=f"http://127.0.0.1:{settings.port}",
    )
    return Viewer(
        signin=signin, policy=policy, artifacts=artifacts, audit=audit, clock=clock,
        static_dir=static_dir, frames=frames,
    )  # fmt: skip
