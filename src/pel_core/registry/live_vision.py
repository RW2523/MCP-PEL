"""Live vision session tools (E4, ADR-0024)."""

from __future__ import annotations

from typing import Any

from pel_core.registry.jobs import JOB_ID_SCHEMA, STATE_SCHEMA, _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass
from pel_core.vision.observation import OBSERVATION_OUT

_SESSION = {"session_id": JOB_ID_SCHEMA}
_FOCUS = {"type": "string", "maxLength": 300}
_INTERVAL = {"type": "number", "minimum": 0.5, "maximum": 60}
_COUNTS: dict[str, Any] = {
    "frames_received": {"type": "integer", "minimum": 0},
    "frames_processed": {"type": "integer", "minimum": 0},
    "frames_skipped": {"type": "integer", "minimum": 0},
}
VISION_SESSION_RESULT: dict[str, Any] = _closed(
    {
        **_COUNTS,
        "ended": {"type": "string", "enum": ["time_limit", "stopped"]},
        "median_latency_ms": {"type": ["integer", "null"]},
        "max_latency_ms": {"type": ["integer", "null"]},
    },
    ["frames_received", "frames_processed", "frames_skipped", "ended"],
)
"""What a finished session stores: counts and timings, never a frame or an observation."""

START_VISION_SESSION = CapabilityDefinition(
    name="start_vision_session",
    version="0.1.0",
    description=(
        "Start a live vision session: the person opens the managed viewer's camera page and "
        "their sampled frames are observed by the local vision model. Frames stay in memory on "
        "the Spark and are never stored. Optional focus question; up to 10 minutes."
    ),
    input_schema=_closed(
        {
            "focus": _FOCUS,
            "interval_seconds": _INTERVAL,
            "minutes": {"type": "integer", "minimum": 1, "maximum": 10},
        },
        [],
    ),
    output_schema=_closed(
        {**_SESSION, "state": STATE_SCHEMA, "viewer_path": {"type": "string", "maxLength": 80}},
        ["session_id", "state", "viewer_path"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
GET_VISION_OBSERVATIONS = CapabilityDefinition(
    name="get_vision_observations",
    version="0.2.0",
    description=(
        "Read the latest observations (at most 20) of your live vision session, after an "
        "optional sequence number, and the seconds it has left (null while the model loads). "
        "Observations end with the session."
    ),
    input_schema=_closed({**_SESSION, "since": {"type": "integer", "minimum": 0}}, ["session_id"]),
    output_schema=_closed(
        {
            **_SESSION,
            "state": STATE_SCHEMA,
            "focus": _FOCUS,
            "interval_seconds": _INTERVAL,
            "seconds_left": {"type": ["integer", "null"], "minimum": 0, "maximum": 600},
            **_COUNTS,
            "observations": {"type": "array", "maxItems": 20, "items": OBSERVATION_OUT},
        },
        ["session_id", "state", "observations"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
UPDATE_VISION_SESSION = CapabilityDefinition(
    name="update_vision_session",
    version="0.1.0",
    description="Change your live session's focus question or frame interval while it runs.",
    input_schema=_closed(
        {**_SESSION, "focus": _FOCUS, "interval_seconds": _INTERVAL}, ["session_id"]
    ),
    output_schema=_closed(
        {**_SESSION, "focus": _FOCUS, "interval_seconds": _INTERVAL},
        ["session_id", "focus", "interval_seconds"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
STOP_VISION_SESSION = CapabilityDefinition(
    name="stop_vision_session",
    version="0.1.0",
    description="Stop your live vision session; its frames and observations are dropped.",
    input_schema=_closed(dict(_SESSION), ["session_id"]),
    output_schema=_closed({**_SESSION, "state": STATE_SCHEMA}, ["session_id", "state"]),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    destructive=True,  # it ends a running session
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
LIVE_VISION_CAPABILITIES = (
    START_VISION_SESSION,
    GET_VISION_OBSERVATIONS,
    UPDATE_VISION_SESSION,
    STOP_VISION_SESSION,
)
