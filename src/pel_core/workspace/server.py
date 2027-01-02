"""Build the workspace for the gateway (W1, ADR-0035): its own client, audience, scope and cookies,
served on loopback and, like the viewer, on the tailnet name when the gateway has one."""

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
from pel_core.speech.live import LiveVoice
from pel_core.viewer.server import tailnet_origin
from pel_core.web.session import OidcClient, Resolver, SessionStore, Transport
from pel_core.web.signin import HostSignIn, SignIn
from pel_core.workspace.app import SESSION_COOKIE, STATE_COOKIE, Service, Workspace
from pel_core.workspace.chat import ChatApi
from pel_core.workspace.conversations import ConversationStore
from pel_core.workspace.manager import ConversationManager
from pel_core.workspace.preferences import PreferenceStore
from pel_core.workspace.voice import VoiceApi

CLIENT_ID = "pel-workspace"
STATIC_DIR = Path(__file__).resolve().parents[3] / "console" / "dist"


def tool_groups() -> dict[str, str]:
    """Each tool's catalog group (``pel_core.catalog``, the one list of tool groups)."""
    from pel_core.catalog import all_groups  # late: it reads the repository's reviewed files

    return {c.name: title for title, _, defined in all_groups()[0] for c in defined}


def build_workspace(
    settings: Settings,
    clock: Clock,
    *,
    keys: IssuerKeys,
    resolver: Resolver,
    service: Service,
    policy: CedarPolicyEngine,
    preferences: PreferenceStore,
    audit: AuditSink,
    client_id: str = CLIENT_ID,
    oidc_transport: Transport | None = None,
    static_dir: Path | None = STATIC_DIR,
    conversations: ConversationStore | None = None,
    voice: LiveVoice | None = None,
    artifacts: ArtifactStore | None = None,
) -> Workspace:
    issuer = str(settings.issuer_url).rstrip("/")
    internal = str(settings.issuer_keys_url or settings.issuer_url).rstrip("/")
    secret = read_secret(settings.secrets_dir, f"oidc-{client_id}")
    verifier = JwtVerifier(
        issuer=issuer, audience=CLIENT_ID, keys=keys, clock=clock, required_scope=CLIENT_ID
    )

    def signin_at(origin: str, *, secure: bool) -> SignIn:
        oidc = OidcClient(
            client_id=client_id,
            client_secret=secret,
            authorization_endpoint=f"{issuer}/protocol/openid-connect/auth",
            token_endpoint=f"{internal}/protocol/openid-connect/token",
            redirect_uri=f"{origin}/workspace/auth/callback",
            scope=CLIENT_ID,
            transport=oidc_transport,
        )
        return SignIn(
            sessions=SessionStore(oidc, verifier, resolver),
            session_cookie=SESSION_COOKIE,
            state_cookie=STATE_COOKIE,
            prefix="/workspace",
            origin=origin,
            secure_cookies=secure,
        )

    loopback = signin_at(f"http://127.0.0.1:{settings.port}", secure=False)
    public = tailnet_origin(settings)
    signin = HostSignIn(
        sessions=loopback.sessions,
        session_cookie=SESSION_COOKIE,
        state_cookie=STATE_COOKIE,
        prefix="/workspace",
        origin=loopback.origin,
        public=signin_at(public, secure=True) if public else None,
        public_host=settings.public_host if public else None,
    )
    workspace = Workspace(
        signin=signin, service=service, policy=policy, preferences=preferences, audit=audit,
        groups=tool_groups(), clock=clock, static_dir=static_dir, artifacts=artifacts,
        voice=VoiceApi(voice, service, audit, clock) if voice is not None else None,
    )  # fmt: skip
    if conversations is not None:  # W2 (ADR-0036): conversations on the same call path
        manager = ConversationManager(
            conversations, service, retention_days=settings.workspace_retention_days, clock=clock,
            assistant_on=True, watch_on=settings.stream_text_answers,
        )  # fmt: skip
        workspace.chat = ChatApi(manager, conversations, policy, preferences, workspace.record)
    return workspace
