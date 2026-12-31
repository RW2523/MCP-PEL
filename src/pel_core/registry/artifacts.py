"""Managed private artifacts (P5.1). Bytes go in; only opaque handles and metadata come out.
Raw bytes are never returned over MCP: reading them is for the separately authenticated managed
viewer (P8), reauthorized per read (blueprint 9.4)."""

from __future__ import annotations

from typing import Any

from pel_core.media.jpeg import JPEG
from pel_core.media.office import DOCX, PDF, XLSX
from pel_core.media.pptx import PPTX
from pel_core.media.wav import WAV
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

ARTIFACT_ID_SCHEMA: dict[str, Any] = {"type": "string", "pattern": "^art-[0-9a-f]{32}$"}
MAX_UPLOAD_BASE64 = 6_000_000
MAX_VIDEO_BASE64 = 22_400_000
"""A video of up to 16 MiB (ADR-0051). Only the workspace accepts a request that large;
MCP and the application API stop at 6 MB, so there a video holds about 4.4 MB."""
"""About 4.4 MiB of raw bytes."""

_RECORD = _closed(
    {
        "artifact_id": ARTIFACT_ID_SCHEMA,
        "media_type": {
            "type": "string",
            "enum": [
                "image/png",
                JPEG,
                "text/plain",
                "application/json",
                PPTX,
                PDF,
                DOCX,
                XLSX,
                WAV,
                "video/mp4",
            ],  # generated (ADR-0038) or uploaded and rebuilt (ADR-0051)
        },
        "size_bytes": {"type": "integer", "minimum": 0},
        "label": {"type": "string", "enum": ["L0", "L1", "L2", "L3", "L4"]},
        "expires_at": {"type": "string", "format": "date-time"},
    },
    ["artifact_id", "media_type", "size_bytes", "label", "expires_at"],
)

STORE_ARTIFACT = CapabilityDefinition(
    name="store_artifact",
    version="0.1.0",
    description=(
        "Store a PNG or JPEG image, a WAV recording, UTF-8 text, or a PDF, Word, Excel or "
        "PowerPoint file privately and get an opaque handle. Files are checked, metadata removed; "
        "contents never come back over MCP."
    ),
    input_schema=_closed(
        {
            "media_type": {
                "type": "string",
                "enum": ["image/png", JPEG, "text/plain", PPTX, PDF, DOCX, XLSX, WAV, "video/mp4"],
            },
            "content_base64": {"type": "string", "minLength": 4, "maxLength": MAX_VIDEO_BASE64},
            "label": {"type": "string", "enum": ["L1", "L2", "L3"]},
            "ttl_days": {"type": "integer", "minimum": 1, "maximum": 30},
        },
        ["media_type", "content_base64"],
    ),
    output_schema=_RECORD,
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

LIST_ARTIFACTS = CapabilityDefinition(
    name="list_artifacts",
    version="0.1.0",
    description="List your stored artifacts: handles and metadata only.",
    input_schema=_closed({}, []),
    output_schema=_closed(
        {"artifacts": {"type": "array", "maxItems": 100, "items": _RECORD}}, ["artifacts"]
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

DELETE_ARTIFACT = CapabilityDefinition(
    name="delete_artifact",
    version="0.1.0",
    description="Delete one of your stored artifacts.",
    input_schema=_closed({"artifact_id": ARTIFACT_ID_SCHEMA}, ["artifact_id"]),
    output_schema=_closed(
        {"artifact_id": ARTIFACT_ID_SCHEMA, "deleted": {"type": "boolean", "enum": [True]}},
        ["artifact_id", "deleted"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    destructive=True,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

ARTIFACT_CAPABILITIES = (STORE_ARTIFACT, LIST_ARTIFACTS, DELETE_ARTIFACT)
