"""A real gateway on a real loopback socket, and helpers to talk to it over HTTP."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from pel_core.gateway.app import LOOPBACK_HOST, MCP_PATH, DevGateway, build_dev_gateway
from pel_core.settings import Settings


class ShiftableClock:
    """Real time plus an offset, so the SDK's own expiry check and ours agree."""

    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset


@dataclass
class LiveGateway:
    gateway: DevGateway
    clock: ShiftableClock
    port: int

    @property
    def url(self) -> str:
        return f"http://{LOOPBACK_HOST}:{self.port}{MCP_PATH}"

    @property
    def origin(self) -> str:
        return f"http://{LOOPBACK_HOST}:{self.port}"

    def token(self, principal_key: str) -> str:
        return self.gateway.identity.issue_token(principal_key)

    def session(
        self, token: str | None, work: Callable[[Client], Awaitable[Any]], mode: str = "auto"
    ) -> Any:
        """Open an MCP client session as the holder of ``token`` and run ``work`` in it."""

        async def run() -> Any:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            async with (
                httpx2.AsyncClient(headers=headers) as http,
                Client(streamable_http_client(self.url, http_client=http), mode=mode) as client,
            ):
                return await work(client)

        return asyncio.run(run())

    def post(self, body: Any, *, token: str | None = None, **headers: str) -> httpx2.Response:
        """One raw HTTP POST to the MCP endpoint."""
        sent = {"Accept": "application/json, text/event-stream", **headers}
        if token:
            sent["Authorization"] = f"Bearer {token}"
        kwargs: dict[str, Any] = (
            {"content": body} if isinstance(body, (bytes, str)) else {"json": body}
        )
        if isinstance(body, (bytes, str)):
            sent.setdefault("Content-Type", "application/json")
        with httpx2.Client() as http:
            return http.post(self.url, headers=sent, **kwargs)


@pytest.fixture
def live(test_settings: Settings) -> Iterator[LiveGateway]:
    clock = ShiftableClock()
    gateway = build_dev_gateway(test_settings, clock)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind((LOOPBACK_HOST, 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(gateway.app, log_level="warning", access_log=False, lifespan="on")
    )
    thread = threading.Thread(
        target=lambda: asyncio.run(server.serve(sockets=[listener])), daemon=True
    )
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline or not thread.is_alive():
            raise RuntimeError("gateway did not start")
        time.sleep(0.01)
    try:
        yield LiveGateway(gateway=gateway, clock=clock, port=port)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        gateway.close()
