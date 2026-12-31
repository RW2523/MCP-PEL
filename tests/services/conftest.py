"""Fixtures for tests against the real local services. Synthetic identities and data only."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
import socket
import threading
import time
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx2
import pytest
import uvicorn
from sqlalchemy import Engine, text

from pel_core.cli import revoke_grant
from pel_core.clock import utc_now
from pel_core.db.engine import make_engine
from pel_core.gateway.app import LOOPBACK_HOST, RealGateway, build_real_gateway
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from tests.conftest import POLICY_DIR

pytestmark = pytest.mark.services


@pytest.fixture(scope="session")
def real_settings() -> Settings:
    return Settings.from_operator_file().model_copy(
        update={
            "policy_dir": POLICY_DIR,
            "enable_mock_jobs": True,
        }  # service tests use the test job
    )


@pytest.fixture(scope="session")
def identities(real_settings: Settings) -> dict[str, Any]:
    return dict(json.loads((real_settings.secrets_dir / "dev-identities.json").read_text()))


@pytest.fixture(scope="session")
def migrator(real_settings: Settings) -> Iterator[Engine]:
    engine = make_engine(real_settings, "migrator", pool_size=2)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(real_settings: Settings) -> Iterator[Engine]:
    engine = make_engine(real_settings, "app", pool_size=2)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def query_engine(real_settings: Settings) -> Iterator[Engine]:
    engine = make_engine(real_settings, "query", pool_size=2)
    yield engine
    engine.dispose()


class Tokens:
    """Gets real access tokens from Keycloak for synthetic users. Never logs them."""

    def __init__(self, identities: dict[str, Any]) -> None:
        self.ids = identities

    def password(self, client: str, user: str, *, other_realm: bool = False) -> str:
        endpoint = self.ids["other_token_endpoint" if other_realm else "token_endpoint"]
        secret = (
            self.ids["other_client_secret"]
            if other_realm
            else self.ids["clients"][client]["secret"]
        )
        password = self.ids["passwords"]["other:" + user if other_realm else user]
        return self._post(
            endpoint,
            {
                "grant_type": "password",
                "client_id": client,
                "client_secret": secret,
                "username": user,
                "password": password,
                "scope": "openid",
            },
        )

    def agent(self) -> str:
        return self._post(
            self.ids["token_endpoint"],
            {
                "grant_type": "client_credentials",
                "client_id": "pel-agent-ext-1",
                "client_secret": self.ids["clients"]["pel-agent-ext-1"]["secret"],
            },
        )

    @staticmethod
    def _post(endpoint: str, data: dict[str, str]) -> str:
        response = httpx2.post(endpoint, data=data, timeout=20)
        response.raise_for_status()
        return str(response.json()["access_token"])


@pytest.fixture(scope="session")
def tokens(identities: dict[str, Any]) -> Tokens:
    return Tokens(identities)


def new_grant(
    migrator: Engine, user_id: str, *, minutes: int = 60, purpose: str = "financial_reporting"
) -> str:
    """Revoke the user's active grants and issue a fresh one, so each test has its own budget."""
    now = utc_now()
    with migrator.connect() as db:
        active = (
            db.execute(
                text("SELECT id FROM pel.grants WHERE user_id = :u AND revoked_at IS NULL"),
                {"u": user_id},
            )
            .scalars()
            .all()
        )
    for grant_id in active:
        revoke_grant(migrator, grant_id)
    grant_id = f"grant-test-{secrets.token_hex(6)}"
    with migrator.begin() as db:
        db.execute(
            text(
                "INSERT INTO pel.grants (id, user_id, purpose, issued_at, expires_at, approved_by) "
                "VALUES (:id, :u, :p, :now, :until, 'test')"
            ),
            {
                "id": grant_id,
                "u": user_id,
                "p": purpose,
                "now": now - timedelta(seconds=5),
                "until": now + timedelta(minutes=minutes),
            },
        )
    return grant_id


@dataclass
class LiveReal:
    gateway: RealGateway
    url: str

    def post(self, body: Any, token: str | None = None) -> httpx2.Response:
        headers = {"Accept": "application/json, text/event-stream"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        with httpx2.Client(timeout=30) as http:
            return http.post(self.url, json=body, headers=headers)

    def call(self, token: str, name: str, arguments: Any) -> dict[str, Any]:
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        response = self.post(body, token)
        assert response.status_code == 200, response.status_code
        return dict(response.json()["result"])


@pytest.fixture
def live_real(real_settings: Settings) -> Iterator[LiveReal]:
    """The real-mode gateway on its configured port (tokens carry that audience)."""
    yield from serve(build_real_gateway(real_settings), real_settings)


def serve(gateway: RealGateway, real_settings: Settings) -> Generator[LiveReal, None, None]:
    """Run a built gateway on loopback with its worker until the generator is closed."""
    gateway.start_worker(poll_seconds=0.05)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((LOOPBACK_HOST, real_settings.port))
    server = uvicorn.Server(uvicorn.Config(gateway.app, log_level="warning", access_log=False))
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(sockets=[listener])), daemon=True
    )
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started:
        assert thread.is_alive(), "gateway thread stopped"
        assert time.monotonic() < deadline, "gateway did not start"
        time.sleep(0.02)
    try:
        # Always over loopback, where the gateway is bound: the public name (a Tailscale name
        # once P2.8 is on) need not resolve on the Spark itself. Tokens still carry its audience.
        yield LiveReal(gateway=gateway, url=f"http://127.0.0.1:{real_settings.port}/mcp")
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        gateway.close()


_SCRATCH_COLLECTION = re.compile(r"^pel_(test|device)_[0-9a-f]{8}$")


def drop_collection(settings: Settings, name: str) -> None:
    """Delete a test's own Qdrant collection. Each collection holds open files in Qdrant; 900 left
    behind by earlier runs exhausted its file limit (found 2026-12-22, E4)."""
    if not _SCRATCH_COLLECTION.fullmatch(name):
        raise ValueError("only a test's own collection is dropped")
    httpx2.delete(
        f"http://127.0.0.1:{settings.qdrant_port}/collections/{name}",
        headers={"api-key": read_secret(settings.secrets_dir, "qdrant_api_key")},
        timeout=30,
    )


@pytest.fixture
def scratch_collection(real_settings: Settings, migrator: Engine) -> Iterator[str]:
    """A fresh Qdrant collection name for one test, deleted afterwards. The documents the test
    indexed go too: their passages are in PostgreSQL (ADR-0055), where the next test, signed in as
    the same person, would find them."""
    name = f"pel_test_{secrets.token_hex(4)}"
    with migrator.connect() as db:
        started = db.execute(text("SELECT now()")).scalar_one()
    yield name
    drop_collection(real_settings, name)
    with migrator.begin() as db:
        mine = {"s": started}
        db.execute(text("DELETE FROM pel.document_passages p USING pel.documents d "
                        "WHERE d.id = p.document_id AND d.created_at >= :s"), mine)  # fmt: skip
        db.execute(text("UPDATE pel.documents SET deleted_at = now() "
                        "WHERE created_at >= :s AND deleted_at IS NULL"), mine)  # fmt: skip
