"""``extract_presentation`` (E5a, ADR-0025)."""

from __future__ import annotations

from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

_ART = {"type": "string", "pattern": "^art-[0-9a-f]{32}$"}
EXTRACT_PRESENTATION = CapabilityDefinition(
    name="extract_presentation",
    version="0.1.0",
    description=(
        "Read one of your stored .pptx presentations (labels L2 and below): each slide's title, "
        "text and speaker notes, read inside MCP-PEL's sandbox. Up to 3 PNG pictures from the "
        "deck are stored as your private artifacts (one day) for analyze_image."
    ),
    input_schema=_closed({"artifact_id": _ART}, ["artifact_id"]),
    output_schema=_closed(
        {
            "result": _closed(
                {
                    "artifact_id": _ART,
                    "slide_count": {"type": "integer", "minimum": 0},
                    "truncated": {"type": "boolean"},
                    "slides": {
                        "type": "array",
                        "maxItems": 40,
                        "items": _closed(
                            {
                                "number": {"type": "integer", "minimum": 1},
                                "title": {"type": "string", "maxLength": 200},
                                "text": {"type": "string", "maxLength": 800},
                                "notes": {"type": "string", "maxLength": 400},
                                "image_ids": {"type": "array", "maxItems": 5, "items": _ART},
                            },
                            ["number", "title", "text", "notes", "image_ids"],
                        ),
                    },
                    "image_ids": {"type": "array", "maxItems": 3, "items": _ART},
                    "first_image_id": {"type": "string", "maxLength": 36},
                    "label": {"type": "string", "enum": ["L0", "L1", "L2"]},
                },
                [
                    "artifact_id",
                    "slide_count",
                    "truncated",
                    "slides",
                    "image_ids",
                    "first_image_id",
                    "label",
                ],
            )
        },
        ["result"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
"""A write: the pictures it copies out become the owner's artifacts."""
