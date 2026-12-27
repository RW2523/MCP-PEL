"""W6: request bodies are bounded before they are read, bad JSON is "invalid", NUL characters
are refused, client text compares safely, and every web app fails closed."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from typing import Any

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Mount, Route
from starlette.testclient import TestClient

from pel_core.web.body import INVALID, has_nul, load_json, read_limited
from pel_core.web.failclosed import FailClosed
from pel_core.web.session import same
from pel_core.workspace.chat import NewConversation, NewMemory, NewMessage, NewProject

SRC = Path(__file__).resolve().parents[2] / "src" / "pel_core"


def request(chunks: list[bytes], declared: int | None = None) -> tuple[Request, list[int]]:
    """A request whose body arrives in ``chunks``; the list counts the chunks the app read."""
    read = [0]
    headers = [] if declared is None else [(b"content-length", str(declared).encode())]

    async def receive() -> dict[str, Any]:
        i = read[0]
        read[0] += 1
        return {"type": "http.request", "body": chunks[i] if i < len(chunks) else b"",
                "more_body": i + 1 < len(chunks)}  # fmt: skip

    scope = {"type": "http", "method": "POST", "path": "/", "headers": headers}
    return Request(scope, receive), read


def test_a_declared_length_over_the_limit_reads_nothing() -> None:
    req, read = request([b"x" * 10] * 100, declared=1000)
    assert asyncio.run(read_limited(req, 100)) is None
    assert read == [0]
    bad, _ = request([b"{}"], declared=None)
    bad.scope["headers"] = [(b"content-length", b"-1")]
    assert asyncio.run(read_limited(bad, 100)) is None


def test_a_streamed_body_stops_being_read_at_the_limit() -> None:
    req, read = request([b"x" * 1000] * 1000)  # a megabyte if read to the end
    assert asyncio.run(read_limited(req, 4096)) is None
    assert read[0] <= 5
    small, _ = request([b'{"a":', b"1}"])
    assert asyncio.run(read_limited(small, 4096)) == b'{"a":1}'


@pytest.mark.parametrize("raw", [b"[" * 100_000 + b"]" * 100_000, b"{", b"\xff", b"nul"])
def test_json_the_parser_cannot_follow_is_invalid_not_an_error(raw: bytes) -> None:
    assert load_json(raw) is INVALID


def test_nul_is_found_in_any_string_or_key() -> None:
    assert has_nul({"a": ["b", {"c": "d\x00"}]})
    assert has_nul({"k\x00": 1})
    assert has_nul(["\x00"])
    assert not has_nul({"a": ["b", {"c": 1, "d": None, "e": 2.5}], "f": "\\u0000 as text"})


@pytest.mark.parametrize(("model", "body"), [
    (NewConversation, '{"title":"a\\u0000b"}'), (NewMessage, '{"body":"a\\u0000","mode":"text"}'),
    (NewProject, '{"name":"a\\u0000"}'), (NewMemory, '{"body":"a\\u0000"}'),
])  # fmt: skip
def test_workspace_text_with_nul_is_invalid(model: Any, body: str) -> None:
    with pytest.raises(ValueError, match="nul"):
        model.model_validate_json(body)


def test_client_text_compares_safely_even_when_it_is_not_ascii() -> None:
    assert same("abc", "abc")
    assert not same("\u00e9t\u00e9", "abc")
    assert not same("abc", "abcd")


async def broken(request: Request) -> Response:
    raise RecursionError


def test_a_mounted_app_must_fail_closed_itself() -> None:
    """The gateway's FailClosed is too late for a mounted app: the app's own error page answers
    a bare 500 first. Inside the mounted app, the fixed 503 is what leaves."""
    bare = Starlette(routes=[Route("/x", broken)])
    guarded = Starlette(routes=[Route("/x", broken)], middleware=[Middleware(FailClosed)])
    outer = Starlette(routes=[Mount("/bare", bare), Mount("/guarded", guarded)])
    outer.add_middleware(FailClosed)
    http = TestClient(outer, raise_server_exceptions=False)
    assert http.get("/bare/x").status_code == 500
    answer = http.get("/guarded/x")
    assert (answer.status_code, answer.json()) == (503, {"error": "unavailable"})


def test_every_web_app_in_the_source_fails_closed() -> None:
    """Each ``Starlette(...)`` MCP-PEL builds lists ``Middleware(FailClosed)`` (or, for the MCP
    app the SDK builds, adds it with ``add_middleware``)."""
    found = []
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Starlette":
                middleware = next((k.value for k in node.keywords if k.arg == "middleware"), None)
                listed = ast.unparse(middleware) if middleware is not None else ""
                found.append((path.name, "Middleware(FailClosed)" in listed))
    assert found, "no Starlette apps found"
    assert all(ok for _, ok in found), [name for name, ok in found if not ok]
    gateway = (SRC / "gateway" / "app.py").read_text()
    assert "app.add_middleware(FailClosed)" in gateway
