"""The last line of every MCP-PEL HTTP app (P9): an unhandled error becomes a fixed 503.

Found by the failure drills: with PostgreSQL down, identity resolution raised inside the
authentication middleware and the server answered a bare 500 and logged a full traceback.
Nothing was released, but the caller learned nothing useful and the log carried driver detail.
Now: a fixed JSON body, no detail, and one log line with the error's type only.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_logger = logging.getLogger("pel.http")
BODY = json.dumps({"error": "unavailable"}).encode()


class FailClosed:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracked(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked)
        except Exception as error:  # the fail-closed boundary: nothing escapes as detail
            _logger.error("request failed: %s", type(error).__name__)
            if started:
                return  # headers already went out; the connection ends without more data
            headers: list[Any] = [
                (b"content-type", b"application/json"),
                (b"cache-control", b"no-store"),
                (b"content-length", str(len(BODY)).encode()),
            ]
            await send({"type": "http.response.start", "status": 503, "headers": headers})
            await send({"type": "http.response.body", "body": BODY})
