"""Helpers for writing an adapter the way the reviewed ones are written (ADR-0040).

An adapter built with these refuses without a grant, parses its parameters into a strict model,
honours cancellation, and talks only to its own application on 127.0.0.1 without following
redirects. None of this replaces the gateway's checks; it keeps a new adapter from weakening them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

import httpx2
from pydantic import BaseModel, ValidationError

from pel_core.adapters.base import AdapterCanceled, AdapterRefused
from pel_core.jobs.grants import SignedGrant

_LOOPBACK = re.compile(r"^http://127\.0\.0\.1:(\d{4,5})$")
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def require_grant(grant: SignedGrant | None) -> SignedGrant:
    """The worker verified the grant; an adapter still refuses to run without one."""
    if grant is None:
        raise AdapterRefused("no_grant")
    return grant


def parse[M: BaseModel](model: type[M], parameters: Mapping[str, Any]) -> M:
    """Parameters as a strict model, or a refusal that names no field and echoes no value."""
    try:
        return model.model_validate(dict(parameters))
    except ValidationError:
        raise AdapterRefused("invalid_parameters") from None


def check_cancel(should_cancel: Callable[[], bool]) -> None:
    """Call between units of work."""
    if should_cancel():
        raise AdapterCanceled


def loopback_url(base_url: str) -> str:
    """Only MCP-PEL's own application on 127.0.0.1 with an explicit port."""
    match = _LOOPBACK.match(base_url)
    if match is None or not 1024 <= int(match.group(1)) <= 65535:
        raise ValueError("an adapter talks only to http://127.0.0.1:<port>")
    return base_url


def loopback_client(
    base_url: str, timeout: float, transport: httpx2.BaseTransport | None = None
) -> httpx2.Client:
    """An HTTP client bound to one loopback application; redirects are never followed."""
    return httpx2.Client(base_url=loopback_url(base_url), timeout=timeout,
                         follow_redirects=False, transport=transport)  # fmt: skip


def bounded_json(response: httpx2.Response) -> dict[str, Any]:
    """A JSON object of at most ``MAX_RESPONSE_BYTES``; anything else is a backend error."""
    if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
        raise AdapterRefused("backend_error")
    try:
        body = response.json()
    except ValueError:
        raise AdapterRefused("backend_error") from None
    if not isinstance(body, dict):
        raise AdapterRefused("backend_error")
    return body
