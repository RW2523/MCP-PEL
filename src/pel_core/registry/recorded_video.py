"""``analyze_video`` and ``process_video`` (ADR-0051): a person's own stored MP4 files."""

from __future__ import annotations

from typing import Any

from pel_core.registry.analysis import _job_output
from pel_core.registry.artifacts import ARTIFACT_ID_SCHEMA
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

MAX_FRAMES = 8
MAX_MOMENT_CHARS, MAX_SUMMARY_CHARS, MAX_WORDS_CHARS = 300, 800, 8_000
MAX_QUESTION_CHARS = 300
MAX_VIDEO_SECONDS = 600
OPERATIONS = ["cut", "picture", "sound"]
_WAIT = {"type": "integer", "minimum": 0, "maximum": 20}
_MS = {"type": "integer", "minimum": 0, "maximum": MAX_VIDEO_SECONDS * 1000}
"""Whole milliseconds: signed requests hold no decimal numbers (ADR-0007)."""
_LABEL = {"type": "string", "enum": ["L0", "L1", "L2", "L3", "L4"]}

VIDEO_ANALYSIS_RESULT = _closed(
    {
        "artifact_id": ARTIFACT_ID_SCHEMA,
        "duration_seconds": {"type": "number", "minimum": 0},
        "width": {"type": "integer", "minimum": 1},
        "height": {"type": "integer", "minimum": 1},
        "moments": {
            "type": "array",
            "maxItems": MAX_FRAMES,
            "items": _closed(
                {
                    "at_seconds": {"type": "number", "minimum": 0},
                    "description": {"type": "string", "maxLength": MAX_MOMENT_CHARS},
                },
                ["at_seconds", "description"],
            ),
        },
        "unread_moments": {"type": "integer", "minimum": 0},
        "summary": {"type": ["string", "null"], "maxLength": MAX_SUMMARY_CHARS},
        "has_sound": {"type": "boolean"},
        "words": {"type": ["string", "null"], "maxLength": MAX_WORDS_CHARS},
        "words_truncated": {"type": "boolean"},
        "model_read": {"type": "boolean"},
        "label": _LABEL,
    },
    ["artifact_id", "duration_seconds", "width", "height", "moments", "unread_moments", "summary",
     "has_sound", "words", "words_truncated", "model_read", "label"],
)  # fmt: skip
VIDEO_PART_RESULT = _closed(
    {
        "artifact_id": ARTIFACT_ID_SCHEMA,
        "source_artifact_id": ARTIFACT_ID_SCHEMA,
        "operation": {"type": "string", "enum": OPERATIONS},
        "media_type": {"type": "string", "enum": ["video/mp4", "image/png", "audio/wav"]},
        "duration_seconds": {"type": ["number", "null"], "minimum": 0},
        "truncated": {"type": "boolean"},
        "label": _LABEL,
    },
    ["artifact_id", "source_artifact_id", "operation", "media_type", "duration_seconds",
     "truncated", "label"],
)  # fmt: skip


def _input(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return _closed({"artifact_id": ARTIFACT_ID_SCHEMA, **properties, "wait_seconds": _WAIT},
                   ["artifact_id", *required])  # fmt: skip


ANALYZE_VIDEO = CapabilityDefinition(
    name="analyze_video",
    version="0.1.0",
    description=(
        "Look at one of your stored MP4 videos (up to 10 minutes, labels up to L2): the local "
        "vision model describes up to 8 pictures spread over it and sums them up, or answers your "
        "question. Speech is written down where speech is on. It sees moments, not every frame, "
        "and may be wrong."
    ),
    input_schema=_input(
        {
            "frames": {"type": "integer", "minimum": 1, "maximum": MAX_FRAMES},
            "question": {"type": "string", "minLength": 1, "maxLength": MAX_QUESTION_CHARS},
        },
        [],
    ),
    output_schema=_job_output(VIDEO_ANALYSIS_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
PROCESS_VIDEO = CapabilityDefinition(
    name="process_video",
    version="0.1.0",
    description=(
        "Make a new private file from one of your stored MP4 videos: cut a part of up to 2 "
        "minutes (optionally smaller or without sound), take one picture (PNG), or take the sound "
        "(WAV). Times are in milliseconds. The original stays; only the new handle comes back."
    ),
    input_schema=_input(
        {
            "operation": {"type": "string", "enum": OPERATIONS},
            "start_ms": _MS,
            "end_ms": _MS,
            "keep_sound": {"type": "boolean"},
            "max_height": {"type": "integer", "enum": [480, 720, 1080]},
        },
        ["operation"],
    ),
    output_schema=_job_output(VIDEO_PART_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
VIDEO_PART_CAPABILITIES = (PROCESS_VIDEO,)
VIDEO_ANALYSIS_CAPABILITIES = (ANALYZE_VIDEO,)
RECORDED_VIDEO_CAPABILITIES = (*VIDEO_ANALYSIS_CAPABILITIES, *VIDEO_PART_CAPABILITIES)
