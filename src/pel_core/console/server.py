"""Build and run the operator console process (P8).

    uv run python -m pel_core.console     # 127.0.0.1:<PEL_CONSOLE_PORT>, default 8766

Refuses to start if any dependency is missing or wrong (the console database role, the policies,
the issuer's keys, the console's own client secret), like the gateway.
"""

from __future__ import annotations

import logging
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, text
from starlette.applications import Starlette

from pel_core.audit.postgres import PostgresAuditLog
from pel_core.budgets import DiskGuard
from pel_core.catalog import catalog
from pel_core.clock import Clock, utc_now
from pel_core.console.app import SESSION_COOKIE, STATE_COOKIE, Console
from pel_core.db.engine import make_engine
from pel_core.identity.jwks import IssuerKeys
from pel_core.identity.registry import RegistryIdentityResolver
from pel_core.identity.tokens import JwtVerifier
from pel_core.orchestration.kube import Kubectl
from pel_core.orchestration.view import OrchestratorView
from pel_core.policy import CedarPolicyEngine, load_policy_set
from pel_core.secrets import SecretFileError, check_owner_only, read_secret
from pel_core.settings import Settings
from pel_core.system import SystemProbe
from pel_core.web.session import OidcClient, SessionStore, Transport
from pel_core.web.signin import SignIn

CLIENT_ID = "pel-console"
STATIC_DIR = Path(__file__).resolve().parents[3] / "console" / "dist"


class ConsoleStartupError(RuntimeError):
    pass


_logger = logging.getLogger("pel.console")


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
        catalog=lambda: catalog(settings),
    )
    kube = None
    if settings.orchestrator == "k3s":
        # The console's read-only K3s identity (E6): owner-only, like every credential, or the
        # console shows K3s as unavailable rather than use an exposed one.
        try:
            check_owner_only(settings.k3s_observer_kubeconfig)
            kube = Kubectl(settings.k3s_observer_kubeconfig)
        except SecretFileError:
            _logger.warning("orchestrated mode: the console's K3s credential is missing or exposed")
    console.disk = DiskGuard(settings.artifact_dir.parent, settings.min_free_disk_mib)
    console.orchestration = OrchestratorView(
        mode=settings.orchestrator, engine=engine, clock=clock, kube=kube,
        node_snapshot=console._measured,
    )  # fmt: skip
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
    scrape = None
    if settings.monitoring_scrape_address is not None:
        # /metrics only, for MCP-PEL's own Prometheus on the no-egress Docker network.
        scrape = threading.Thread(target=_serve_metrics, daemon=True, args=(
            server.console, str(settings.monitoring_scrape_address)))  # fmt: skip
        scrape.start()
    try:
        uvicorn.run(server.app, host="127.0.0.1", port=settings.console_port, log_level="warning",
                    access_log=False)  # fmt: skip
    finally:
        server.close()
    return 0


SCRAPE_PORT = 9466


def metrics_app(console: Console) -> Starlette:
    """The scrape listener: ``/metrics`` and nothing else (no session, no API, no pages)."""
    from starlette.middleware import Middleware
    from starlette.responses import Response
    from starlette.routing import Route

    from pel_core.web.failclosed import FailClosed

    def metrics(request: Any) -> Response:
        return Response(console.metrics_text(), media_type="text/plain; version=0.0.4",
                        headers={"cache-control": "no-store"})  # fmt: skip

    return Starlette(routes=[Route("/metrics", metrics)], middleware=[Middleware(FailClosed)])


def _serve_metrics(console: Console, host: str) -> None:
    import uvicorn

    try:
        uvicorn.run(metrics_app(console), host=host, port=SCRAPE_PORT, log_level="warning",
                    access_log=False)  # fmt: skip
    except (OSError, SystemExit) as error:
        _logger.warning("monitoring scrape listener not started: %s", type(error).__name__)
