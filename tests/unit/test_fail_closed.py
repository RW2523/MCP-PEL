"""P9: an unhandled error in any MCP-PEL HTTP app becomes a fixed 503 with no detail."""

from __future__ import annotations

import logging

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.testclient import TestClient

from pel_core.web.failclosed import FailClosed


async def broken(request: Request) -> Response:
    raise RuntimeError("connection to server at 127.0.0.1:54329 failed: password=hunter2")


async def fine(request: Request) -> Response:
    return JSONResponse({"ok": True})


def test_an_unhandled_error_is_a_fixed_503_and_the_log_has_only_its_type(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = Starlette(routes=[Route("/broken", broken), Route("/fine", fine)])
    app.add_middleware(FailClosed)
    http = TestClient(app, raise_server_exceptions=False)
    response = http.get("/broken")
    assert response.status_code == 503
    assert response.json() == {"error": "unavailable"}
    assert response.headers["cache-control"] == "no-store"
    assert "54329" not in response.text
    assert "hunter2" not in caplog.text
    assert "connection to server" not in caplog.text
    assert any(r.levelno == logging.ERROR and "RuntimeError" in r.getMessage()
               for r in caplog.records)  # fmt: skip
    assert http.get("/fine").json() == {"ok": True}
