"""Bounded request bodies and JSON for the browser apps (W6).

The MCP endpoint has the SDK's own body limit; the workspace, the viewer and the console are
Starlette apps where ``await request.body()`` reads everything a client sends before any size
check. Here a declared ``Content-Length`` over the limit is refused before a byte is read, and a
streamed body is cut off as soon as it passes the limit. JSON that cannot be parsed, including
nesting too deep for the parser, is "invalid", never an unhandled error.
"""

from __future__ import annotations

import json
from typing import Final

from starlette.requests import Request


class _Invalid:
    __slots__ = ()


INVALID: Final = _Invalid()
"""What ``load_json`` returns for anything that is not JSON."""


async def read_limited(request: Request, limit: int) -> bytes | None:
    """The request body, or None if it is (or claims to be) longer than ``limit`` bytes."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > limit):
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)


def load_json(raw: bytes) -> object:
    """Parsed JSON, or ``INVALID`` (bad syntax, bad UTF-8, or nesting the parser cannot follow)."""
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        return INVALID


def has_nul(value: object) -> bool:
    """Whether a NUL character occurs in any string or key of parsed JSON. PostgreSQL text can
    never hold one, so such input is refused as invalid rather than failing at the database."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if "\x00" in item:
                return True
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list | tuple):
            pending.extend(item)
    return False
