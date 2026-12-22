"""One live observation (E4, ADR-0024): `analyze_image` fields plus an answer."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from pel_core.schemas import Contract


class Observation(Contract):
    caption: Annotated[str, Field(max_length=300)]
    objects: Annotated[tuple[Annotated[str, Field(max_length=40)], ...], Field(max_length=10)]
    has_visible_text: bool
    answer: Annotated[str, Field(max_length=300)] = ""


def observation_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["caption", "objects", "has_visible_text", "answer"],
        "properties": {
            "caption": {"type": "string", "maxLength": 300},
            "objects": {
                "type": "array",
                "maxItems": 10,
                "items": {"type": "string", "maxLength": 40},
            },
            "has_visible_text": {"type": "boolean"},
            "answer": {"type": "string", "maxLength": 300},
        },
    }


OBSERVATION_OUT: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["seq", "at", "caption", "objects", "has_visible_text", "answer", "latency_ms"],
    "properties": {
        "seq": {"type": "integer", "minimum": 1},
        "at": {"type": "string", "maxLength": 40},
        "caption": {"type": "string", "maxLength": 300},
        "objects": {"type": "array", "maxItems": 10, "items": {"type": "string", "maxLength": 40}},
        "has_visible_text": {"type": "boolean"},
        "answer": {"type": "string", "maxLength": 300},
        "latency_ms": {"type": "integer", "minimum": 0},
    },
}
"""An observation as it leaves, to the MCP host or the viewer."""
