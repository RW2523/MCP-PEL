"""Build the managed viewer for the gateway (P8): its own client, audience, scope and cookie."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from pel_core.artifacts import ArtifactStore
from pel_core.audit.log import AuditSink
from pel_core.clock import Clock
from pel_core.hr import HrRecords
from pel_core.identity.jwks import IssuerKeys
from pel_core.identity.tokens import JwtVerifier
from pel_core.policy import CedarPolicyEngine
from pel_core.schemas import TrustedContext
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.viewer.app import SESSION_COOKIE, STATE_COOKIE, Viewer
from pel_core.vision.live import LiveFrames
from pel_core.web.session import OidcClient, Resolver, SessionStore, Transport
from pel_core.web.signin import HostSignIn, SignIn

CLIENT_ID = "pel-viewer"
STATIC_DIR = Path(__file__).resolve().parents[3] / "console" / "dist"


def tailnet_origin(settings: Settings) -> str | None:
    """The viewer's tailnet address (E4, ADR-0024), when the gateway has an https public URL
    (P2.8); None keeps the viewer on loopback only."""
    url = settings.effective_public_url
    if url.scheme != "https":
        return None
    return str(url).rstrip("/")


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
    hr: HrRecords | None = None,
    decks: Callable[[TrustedContext, str], str | None] | None = None,
) -> Viewer:
    issuer = str(settings.issuer_url).rstrip("/")
    internal = str(settings.issuer_keys_url or settings.issuer_url).rstrip("/")
    secret = read_secret(settings.secrets_dir, f"oidc-{client_id}")  # this client's
    verifier = JwtVerifier(
        issuer=issuer, audience=CLIENT_ID, keys=keys, clock=clock, required_scope=CLIENT_ID
    )

    def signin_at(origin: str, *, secure: bool) -> SignIn:
        oidc = OidcClient(
            client_id=client_id,
            client_secret=secret,
            authorization_endpoint=f"{issuer}/protocol/openid-connect/auth",
            token_endpoint=f"{internal}/protocol/openid-connect/token",
            redirect_uri=f"{origin}/viewer/auth/callback",
            scope=CLIENT_ID,
            transport=oidc_transport,
        )
        return SignIn(
            sessions=SessionStore(oidc, verifier, resolver),
            session_cookie=SESSION_COOKIE,
            state_cookie=STATE_COOKIE,
            prefix="/viewer",
            origin=origin,
            secure_cookies=secure,
        )

    loopback = signin_at(f"http://127.0.0.1:{settings.port}", secure=False)
    public = tailnet_origin(settings)
    signin = HostSignIn(
        sessions=loopback.sessions,
        session_cookie=SESSION_COOKIE,
        state_cookie=STATE_COOKIE,
        prefix="/viewer",
        origin=loopback.origin,
        public=signin_at(public, secure=True) if public else None,
        public_host=settings.public_host if public else None,
    )
    return Viewer(
        signin=signin, policy=policy, artifacts=artifacts, audit=audit, clock=clock,
        static_dir=static_dir, frames=frames, hr=hr, decks=decks,
    )  # fmt: skip
