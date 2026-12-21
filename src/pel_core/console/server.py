"""Build and run the operator console process (P8).

    uv run python -m pel_core.console     # 127.0.0.1:<PEL_CONSOLE_PORT>, default 8766

Refuses to start if any dependency is missing or wrong (the console database role, the policies,
the issuer's keys, the console's own client secret), like the gateway.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import Engine, text
from starlette.applications import Starlette

from pel_core.audit.postgres import PostgresAuditLog
from pel_core.clock import Clock, utc_now
from pel_core.console.app import SESSION_COOKIE, STATE_COOKIE, Console
from pel_core.db.engine import make_engine
from pel_core.identity.jwks import IssuerKeys
from pel_core.identity.registry import RegistryIdentityResolver
from pel_core.identity.tokens import JwtVerifier
from pel_core.policy import CedarPolicyEngine, load_policy_set
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.system import SystemProbe
from pel_core.web.session import OidcClient, SessionStore, Transport
from pel_core.web.signin import SignIn

CLIENT_ID = "pel-console"
STATIC_DIR = Path(__file__).resolve().parents[3] / "console" / "dist"


class ConsoleStartupError(RuntimeError):
    pass


@dataclass(frozen=True)
class ConsoleServer:
    app: Starlette
    console: Console
    engine: Engine
    url: str

    def close(self) -> None:
        self.engine.dispose()


def build_console(
    settings: Settings,
    clock: Clock = utc_now,
    *,
    keys: IssuerKeys | None = None,
    client_id: str = CLIENT_ID,
    oidc_transport: Transport | None = None,
    static_dir: Path | None = STATIC_DIR,
) -> ConsoleServer:
    url = f"http://127.0.0.1:{settings.console_port}"
    try:
        policies = load_policy_set(settings.policy_dir)
        engine = make_engine(settings, "console")
        with engine.connect() as db:
            db.execute(text("SELECT 1 FROM pel.approvals LIMIT 1"))
        issuer = str(settings.issuer_url).rstrip("/")
        internal = str(settings.issuer_keys_url or settings.issuer_url).rstrip("/")
        keys = keys or IssuerKeys(internal)
        if keys.refresh() < 1:
            raise ConsoleStartupError("the issuer publishes no usable signing key")
        # The secret belongs to the client actually used; audience and scope stay the app's own.
        secret = read_secret(settings.secrets_dir, f"oidc-{client_id}")
    except ConsoleStartupError:
        raise
    except Exception as error:
        raise ConsoleStartupError(f"cannot start the console: {type(error).__name__}") from None
    oidc = OidcClient(
        client_id=client_id,
        client_secret=secret,
        authorization_endpoint=f"{issuer}/protocol/openid-connect/auth",
        token_endpoint=f"{internal}/protocol/openid-connect/token",
        redirect_uri=f"{url}/auth/callback",
        scope=CLIENT_ID,
        transport=oidc_transport,
    )
    verifier = JwtVerifier(
        issuer=issuer, audience=CLIENT_ID, keys=keys, clock=clock, required_scope=CLIENT_ID
    )
    resolver = RegistryIdentityResolver(engine, clock, lambda: policies.version)
    signin = SignIn(
        sessions=SessionStore(oidc, verifier, resolver),
        session_cookie=SESSION_COOKIE,
        state_cookie=STATE_COOKIE,
        prefix="",
        origin=url,
    )
    console = Console(
        engine=engine,
        signin=signin,
        policy=CedarPolicyEngine(policies, clock=clock),
        playground=CedarPolicyEngine(policies, clock=clock),
        audit=PostgresAuditLog(engine),
        clock=clock,
        static_dir=static_dir,
        probe=SystemProbe(folders=mcp_pel_folders(settings)),
    )
    app = console.app([f"127.0.0.1:{settings.console_port}", "127.0.0.1", "localhost"])
    return ConsoleServer(app=app, console=console, engine=engine, url=url)


def mcp_pel_folders(settings: Settings) -> dict[str, Path]:
    """MCP-PEL's own folders, by storage category (E1, ADR-0020). Sizes only; never read."""
    data = Path.home() / ".local/share/mcp-pel"
    return {
        "models": data / "models",
        "ollama_models": data / "ollama",
        "comfyui_models": data / "comfyui",
        "model_caches": data / "vllm-cache",
        "artifacts": settings.artifact_dir,
        "database": data / "pgdata",
        "vectors": data / "qdrant",
        "job_workspace": data / "work",
        "backups": data / "backups",
        "tools": data / "tools",
    }


def main() -> int:
    """Run the console. Like the gateway, a configuration or start-up problem prints one line
    and exits with status 2 instead of a traceback (R25)."""
    import uvicorn

    try:
        settings = Settings.from_operator_file()
    except ValidationError as error:
        print(f"invalid settings: {error.errors()[0]['msg']}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError) as error:
        print(f"invalid settings: {error}", file=sys.stderr)
        return 2
    try:
        server = build_console(settings)
    except ConsoleStartupError as error:
        print(f"refusing to start: {error}", file=sys.stderr)
        return 2
    try:
        uvicorn.run(server.app, host="127.0.0.1", port=settings.console_port, log_level="warning",
                    access_log=False)  # fmt: skip
    finally:
        server.close()
    return 0
