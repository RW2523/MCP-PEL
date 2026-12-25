"""Video generation capabilities (W3, ADR-0038): Wan 2.2 TI2V 5B on MCP-PEL's ComfyUI."""

from __future__ import annotations

from typing import Any

from pel_core.registry.artifacts import ARTIFACT_ID_SCHEMA
from pel_core.registry.documents import _job_output
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

ASPECTS = ["16:9", "9:16", "1:1"]
RESOLUTIONS = ["480p", "720p"]
SIZES: dict[tuple[str, str], tuple[int, int]] = {
    ("720p", "16:9"): (1280, 704), ("720p", "9:16"): (704, 1280), ("720p", "1:1"): (960, 960),
    ("480p", "16:9"): (832, 480), ("480p", "9:16"): (480, 832), ("480p", "1:1"): (640, 640),
}  # fmt: skip
"""Width and height for each choice: multiples of 32, as the Wan 2.2 latent needs."""
_COMMON: dict[str, Any] = {
    "prompt": {"type": "string", "minLength": 1, "maxLength": 500},
    "negative_prompt": {"type": "string", "maxLength": 300},
    "aspect_ratio": {"type": "string", "enum": ASPECTS},
    "resolution": {"type": "string", "enum": RESOLUTIONS},
    "duration_seconds": {"type": "integer", "minimum": 1, "maximum": 5},
    "fps": {"type": "integer", "enum": [16, 24]},
    "steps": {"type": "integer", "minimum": 4, "maximum": 40},
    "seed": {"type": "integer", "minimum": 0, "maximum": 2_147_483_647},
    "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
}
VIDEO_RESULT = _closed(
    {
        "artifact_id": ARTIFACT_ID_SCHEMA,
        "width": {"type": "integer", "minimum": 32},
        "height": {"type": "integer", "minimum": 32},
        "frames": {"type": "integer", "minimum": 1},
        "fps": {"type": "integer", "enum": [16, 24]},
        "duration_seconds": {"type": "number", "minimum": 0},
        "seed": {"type": "integer", "minimum": 0},
        "workflow": {"type": "string", "enum": ["txt2video-wan22-5b-v1", "img2video-wan22-5b-v1"]},
    },
    ["artifact_id", "width", "height", "frames", "fps", "duration_seconds", "seed", "workflow"],
)

GENERATE_VIDEO = CapabilityDefinition(
    name="generate_video",
    version="0.1.0",
    description=(
        "Make a short video from a text description with the local Wan 2.2 model and a reviewed "
        "workflow: 1-5 seconds, 480p or 720p, 16 or 24 fps. The video is stored privately; only "
        "its handle comes back (watch it in the managed viewer). Takes minutes: poll "
        "get_job_status and get_job_result."
    ),
    input_schema=_closed(dict(_COMMON), ["prompt"]),
    output_schema=_job_output(VIDEO_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
GENERATE_VIDEO_FROM_IMAGE = CapabilityDefinition(
    name="generate_video_from_image",
    version="0.1.0",
    description=(
        "Make a short video that starts from one of your stored PNG images, guided by a text "
        "description, with the local Wan 2.2 model and a reviewed workflow. Stored privately; "
        "only its handle comes back."
    ),
    input_schema=_closed({"artifact_id": ARTIFACT_ID_SCHEMA, **_COMMON}, ["artifact_id", "prompt"]),
    output_schema=_job_output(VIDEO_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
LIST_VIDEO_WORKFLOWS = CapabilityDefinition(
    name="list_video_workflows",
    version="0.1.0",
    description="The reviewed video workflows and the choices each accepts. Runs nothing.",
    input_schema=_closed({}, []),
    output_schema=_closed(
        {
            "model": {"type": "string"},
            "licence": {"type": "string"},
            "workflows": {
                "type": "array",
                "maxItems": 4,
                "items": _closed(
                    {
                        "tool": {
                            "type": "string",
                            "enum": ["generate_video", "generate_video_from_image"],
                        },
                        "workflow": {"type": "string"},
                        "input": {"type": "string", "enum": ["text", "image_and_text"]},
                    },
                    ["tool", "workflow", "input"],
                ),
            },
            "aspect_ratios": {"type": "array", "items": {"type": "string", "enum": ASPECTS}},
            "resolutions": {"type": "array", "items": {"type": "string", "enum": RESOLUTIONS}},
            "max_duration_seconds": {"type": "integer"},
            "frame_rates": {"type": "array", "items": {"type": "integer"}},
        },
        [
            "model",
            "licence",
            "workflows",
            "aspect_ratios",
            "resolutions",
            "max_duration_seconds",
            "frame_rates",
        ],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
VIDEO_CAPABILITIES = (GENERATE_VIDEO, GENERATE_VIDEO_FROM_IMAGE, LIST_VIDEO_WORKFLOWS)
VIDEO_JOBS = ("generate_video", "generate_video_from_image")


def video_listing(resolutions: tuple[str, ...] = ("480p",)) -> dict[str, Any]:
    """The reviewed workflows and the choices offered on this Spark now (720p only when
    ``PEL_VIDEO_ALLOW_720P`` is on)."""
    return {
        "model": "Wan 2.2 TI2V 5B (fp16)",
        "licence": "Apache-2.0",
        "workflows": [
            {"tool": "generate_video", "workflow": "txt2video-wan22-5b-v1", "input": "text"},
            {
                "tool": "generate_video_from_image",
                "workflow": "img2video-wan22-5b-v1",
                "input": "image_and_text",
            },
        ],
        "aspect_ratios": ASPECTS,
        "resolutions": [r for r in RESOLUTIONS if r in resolutions],
        "max_duration_seconds": 5,
        "frame_rates": [16, 24],
    }
