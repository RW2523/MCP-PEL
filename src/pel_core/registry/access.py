"""``request_access`` and ``get_access_status`` (F1, ADR-0033): ask the owner for a grant."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

REQUEST_ID: dict[str, Any] = {"type": "string", "pattern": "^areq-[0-9a-f]{32}$"}
TIME: dict[str, Any] = {"type": "string", "format": "date-time", "maxLength": 40}
STATES = ["pending", "approved", "denied", "expired"]


def access_capabilities(
    purposes: Sequence[str],
) -> tuple[CapabilityDefinition, CapabilityDefinition]:
    purpose = {"type": "string", "enum": sorted(purposes)}
    entry = _closed(
        {
            "request_id": REQUEST_ID,
            "purpose": purpose,
            "minutes": {"type": "integer", "minimum": 1, "maximum": 1440},
            "status": {"type": "string", "enum": STATES},
            "requested_at": TIME,
            "expires_at": TIME,
            "decided_at": {**TIME, "type": ["string", "null"]},
            "grant_id": {"type": ["string", "null"], "pattern": "^grant-[A-Za-z0-9-]{1,64}$"},
        },
        ["request_id", "purpose", "minutes", "status", "requested_at", "expires_at",
         "decided_at", "grant_id"],
    )  # fmt: skip
    request = CapabilityDefinition(
        name="request_access",
        version="0.1.0",
        description=(
            "Ask the owner for a time-limited grant for a purpose your role allows, with a short "
            "reason. It grants nothing by itself: the owner decides. See get_access_status."
        ),
        input_schema=_closed(
            {
                "purpose": purpose,
                "minutes": {"type": "integer", "minimum": 1, "maximum": 1440},
                "reason": {"type": "string", "minLength": 1, "maxLength": 300},
            },
            ["purpose", "minutes", "reason"],
        ),
        output_schema=entry,
        side_effect=SideEffectClass.PRIVATE_WRITE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )
    status = CapabilityDefinition(
        name="get_access_status",
        version="0.1.0",
        description="Your own access requests (newest first) and what the owner decided.",
        input_schema=_closed({}, []),
        output_schema=_closed(
            {"requests": {"type": "array", "maxItems": 20, "items": entry}}, ["requests"]
        ),
        side_effect=SideEffectClass.NONE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )
    return request, status
