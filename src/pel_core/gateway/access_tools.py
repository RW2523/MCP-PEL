"""Handlers for ``request_access`` and ``get_access_status`` (F1, ADR-0033)."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.access_requests import AccessRequest, AccessRequests
from pel_core.guard import parse_arguments
from pel_core.schemas import Contract, TrustedContext

Payload = dict[str, JsonValue]


class AccessRequestArguments(Contract):
    purpose: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    minutes: Annotated[int, Field(ge=1, le=1440)]
    reason: Annotated[str, Field(min_length=1, max_length=300)]


class _NoArguments(Contract):
    pass


def _time(value: Any) -> str | None:
    return None if value is None else value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _entry(found: AccessRequest) -> Payload:
    return {
        "request_id": found.id, "purpose": found.purpose, "minutes": found.minutes,
        "status": found.status, "requested_at": _time(found.requested_at),
        "expires_at": _time(found.expires_at), "decided_at": _time(found.decided_at),
        "grant_id": found.grant_id,
    }  # fmt: skip


class AccessTools:
    def __init__(self, requests: AccessRequests) -> None:
        self._requests = requests

    def request_access(self, ctx: TrustedContext, arguments: Any) -> Payload:
        asked = parse_arguments(AccessRequestArguments, arguments, max_bytes=4_000)
        return _entry(self._requests.request(ctx, asked.purpose, asked.minutes, asked.reason))

    def get_access_status(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        return {"requests": [_entry(r) for r in self._requests.mine(ctx)]}
