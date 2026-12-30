"""Speech and voice tools (A1, ADR-0050)."""

from __future__ import annotations

from typing import Any

from pel_core.registry.jobs import JOB_ID_SCHEMA, STATE_SCHEMA, WAITING_SCHEMA, _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass
from pel_core.speech.engine import MAX_TRANSCRIPT_CHARS, VOICE_NAMES
from pel_core.speech.live import MAX_MINUTES

_ARTIFACT = {"type": "string", "pattern": "^art-[0-9a-f]{32}$"}
_VOICE = {"type": "string", "enum": list(VOICE_NAMES)}
_WAIT = {"type": "integer", "minimum": 0, "maximum": 20}
_SECONDS = {"type": "number", "minimum": 0}
MAX_AUDIO_TEXT_CHARS = 2_000

TRANSCRIPT_RESULT = _closed(
    {
        "artifact_id": _ARTIFACT,
        "text": {"type": "string", "maxLength": MAX_TRANSCRIPT_CHARS},
        "truncated": {"type": "boolean"},
        "duration_seconds": _SECONDS,
        "label": {"type": "string", "enum": ["L0", "L1", "L2"]},
    },
    ["artifact_id", "text", "truncated", "duration_seconds", "label"],
)
AUDIO_RESULT = _closed(
    {"artifact_id": _ARTIFACT, "voice": _VOICE, "duration_seconds": _SECONDS},
    ["artifact_id", "voice", "duration_seconds"],
)
VOICE_SESSION_RESULT = _closed(
    {
        "turns": {"type": "integer", "minimum": 0},
        "ended": {"type": "string", "enum": ["time_limit", "idle"]},
    },
    ["turns", "ended"],
)
"""What a finished session stores: how many turns and why it ended, never a word of it."""


def _job_output(result: dict[str, Any]) -> dict[str, Any]:
    return _closed(
        {
            "job_id": JOB_ID_SCHEMA, "state": STATE_SCHEMA, "attempts": {"type": "integer"},
            "waiting_for": WAITING_SCHEMA,
            "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
            "result": result,
        },
        ["job_id", "state", "attempts"],
    )  # fmt: skip


TRANSCRIBE_AUDIO = CapabilityDefinition(
    name="transcribe_audio",
    version="0.1.0",
    description=(
        "Write down the speech in one of your stored WAV recordings (labels up to L2), with a "
        "local model for 25 European languages, English included. It may mishear; an empty text "
        "means no speech was found."
    ),
    input_schema=_closed({"artifact_id": _ARTIFACT, "wait_seconds": _WAIT}, ["artifact_id"]),
    output_schema=_job_output(TRANSCRIPT_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
GENERATE_AUDIO = CapabilityDefinition(
    name="generate_audio",
    version="0.1.0",
    description=(
        "Speak a text you send in English with a local stock voice. The WAV file is stored "
        "privately; you get its handle, and it plays in the managed viewer."
    ),
    input_schema=_closed(
        {
            "text": {"type": "string", "minLength": 1, "maxLength": MAX_AUDIO_TEXT_CHARS},
            "voice": _VOICE,
            "speed_percent": {"type": "integer", "minimum": 70, "maximum": 130},
            "wait_seconds": _WAIT,
        },
        ["text"],
    ),
    output_schema=_job_output(AUDIO_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
START_VOICE_SESSION = CapabilityDefinition(
    name="start_voice_session",
    version="0.1.0",
    description=(
        "Start a voice session of at most 10 minutes: the person opens a conversation in the "
        "workspace, talks, sees the words and hears the answers. Sound stays in memory on the "
        "Spark. Spoken requests get exactly the checks typed ones do."
    ),
    input_schema=_closed(
        {"minutes": {"type": "integer", "minimum": 1, "maximum": MAX_MINUTES}, "voice": _VOICE}, []
    ),
    output_schema=_closed(
        {"session_id": JOB_ID_SCHEMA, "state": STATE_SCHEMA,
         "workspace_path": {"type": "string", "maxLength": 80}},
        ["session_id", "state", "workspace_path"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)  # fmt: skip
STOP_VOICE_SESSION = CapabilityDefinition(
    name="stop_voice_session",
    version="0.1.0",
    description="Stop your voice session; the workspace turns the microphone off.",
    input_schema=_closed({"session_id": JOB_ID_SCHEMA}, ["session_id"]),
    output_schema=_closed(
        {"session_id": JOB_ID_SCHEMA, "state": STATE_SCHEMA}, ["session_id", "state"]
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    destructive=True,  # it ends a running session
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
AUDIO_CAPABILITIES = (TRANSCRIBE_AUDIO, GENERATE_AUDIO)
VOICE_CAPABILITIES = (START_VOICE_SESSION, STOP_VOICE_SESSION)
SPEECH_CAPABILITIES = (*AUDIO_CAPABILITIES, *VOICE_CAPABILITIES)
