"""Job capabilities (P3.2). Exposed only when the gateway has a job store (real mode)."""

from __future__ import annotations

from typing import Any

from pel_core.jobs.states import JobState
from pel_core.registry.builtin import COMPARE_PRIVATELY, COMPUTE_PRIVATELY
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

JOB_ID_SCHEMA: dict[str, Any] = {"type": "string", "pattern": "^job-[0-9a-f]{32}$"}
STATE_SCHEMA: dict[str, Any] = {"type": "string", "enum": [s.value for s in JobState]}
WAITING_SCHEMA: dict[str, Any] = {"type": "string", "enum": ["model_start"]}
"""Present only while a running job waits for its local model to start."""


def _closed(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": properties,
    }


_JOB_REF = _closed({"job_id": JOB_ID_SCHEMA}, ["job_id"])
_MOCK_RESULT = _closed({"value": {"type": "integer"}}, ["value"])
TEXT_RESULT = _closed(
    {
        "text": {"type": "string", "maxLength": 32000},
        "model": {"type": "string", "enum": ["qwen4-35b-a3b", "qwen3-8b-fp8"]},
        "completion_tokens": {"type": "integer", "minimum": 0},
        "backend": {"type": "string", "enum": ["ollama-qwen4", "trtllm-qwen3-8b"]},
    },
    ["text", "model", "completion_tokens"],
)
_STATUS = _closed(
    {
        "job_id": JOB_ID_SCHEMA,
        "state": STATE_SCHEMA,
        "attempts": {"type": "integer"},
        "waiting_for": WAITING_SCHEMA,
    },
    ["job_id", "state", "attempts"],
)

SUBMIT_MOCK_TASK = CapabilityDefinition(
    name="submit_mock_task",
    version="0.1.0",
    description=(
        "Start a test job that waits for a while and then returns a number. Touches no data. "
        "Returns a job id to poll with get_job_status."
    ),
    input_schema=_closed(
        {
            "duration_ms": {"type": "integer", "minimum": 1, "maximum": 60000},
            "value": {"type": "integer", "minimum": 0, "maximum": 1000000},
            "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_-]{8,64}$"},
        },
        ["duration_ms", "value"],
    ),
    output_schema=_STATUS,
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

GET_JOB_STATUS = CapabilityDefinition(
    name="get_job_status",
    version="0.2.0",
    description=(
        "The state of one of your jobs. waiting_for model_start means a local model is loading, "
        "often for 2 to 5 minutes: the job is not stuck, so ask again about every 30 seconds."
    ),
    input_schema=_JOB_REF,
    output_schema=_STATUS,
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

CANCEL_JOB = CapabilityDefinition(
    name="cancel_job",
    version="0.1.0",
    description="Cancel one of your jobs. Queued jobs stop at once; running jobs are asked to.",
    input_schema=_JOB_REF,
    output_schema=_STATUS,
    side_effect=SideEffectClass.PRIVATE_WRITE,
    destructive=True,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)


GENERATE_TEXT = CapabilityDefinition(
    name="generate_text",
    version="0.1.0",
    description=(
        "Generate text with a local model from text you supply; reads no stored data. "
        "preference quality (default): Qwen4-35B-A3B; speed: the fastest measured backend for "
        "this request (the result names the model). Then poll get_job_status and "
        "get_job_result. A cold start takes minutes."
    ),
    input_schema=_closed(
        {
            "prompt": {"type": "string", "minLength": 1, "maxLength": 16000},
            "max_tokens": {"type": "integer", "minimum": 1, "maximum": 2048},
            "preference": {"type": "string", "enum": ["quality", "speed"]},
            "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
            "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_-]{8,64}$"},
        },
        ["prompt"],
    ),
    output_schema=_closed(
        {
            "job_id": JOB_ID_SCHEMA,
            "state": STATE_SCHEMA,
            "attempts": {"type": "integer"},
            "waiting_for": WAITING_SCHEMA,
            "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
            "result": TEXT_RESULT,
        },
        ["job_id", "state", "attempts"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
"""Registered only when local inference is enabled (P4.2)."""

STRUCTURED_RESULT = _closed(
    {
        "valid": {"type": "boolean"},
        "output_json": {"type": ["string", "null"], "maxLength": 16000},
        "problems": {"type": "array", "maxItems": 10, "items": {"type": "string",
                                                                "maxLength": 200}},
        "attempts": {"type": "integer", "minimum": 1, "maximum": 2},
        "model": {"type": "string", "enum": ["qwen4-35b-a3b"]},
    },
    ["valid", "output_json", "problems", "attempts", "model"],
)  # fmt: skip
GENERATE_STRUCTURED_OUTPUT = CapabilityDefinition(
    name="generate_structured_output",
    version="0.1.0",
    description=(
        "Turn text you supply into one JSON object in the shape of your own JSON Schema, with the "
        "local Qwen4 model. The answer is validated; output_json is null if it does not fit. "
        "Subset: closed objects, arrays, scalars, enum, bounds; no $ref or pattern. Then poll "
        "get_job_result."
    ),
    input_schema=_closed(
        {
            "prompt": {"type": "string", "minLength": 1, "maxLength": 16000},
            "json_schema": {"type": "string", "minLength": 2, "maxLength": 8000},
            "max_tokens": {"type": "integer", "minimum": 16, "maximum": 4096},
            "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
            "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_-]{8,64}$"},
        },
        ["prompt", "json_schema"],
    ),
    output_schema=_closed(
        {
            "job_id": JOB_ID_SCHEMA,
            "state": STATE_SCHEMA,
            "attempts": {"type": "integer"},
            "waiting_for": WAITING_SCHEMA,
            "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
            "result": STRUCTURED_RESULT,
        },
        ["job_id", "state", "attempts"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
"""ADR-0047. Registered with local inference."""

IMAGE_RESULT = _closed(
    {
        "artifact_id": {"type": "string", "pattern": "^art-[0-9a-f]{32}$"},
        "task": {"type": "string", "enum": ["describe", "list_objects"]},
        "caption": {"type": "string", "maxLength": 300},
        "objects": {"type": "array", "maxItems": 10, "items": {"type": "string", "maxLength": 40}},
        "has_visible_text": {"type": "boolean"},
    },
    ["artifact_id", "task", "caption", "objects", "has_visible_text"],
)

ANALYZE_IMAGE = CapabilityDefinition(
    name="analyze_image",
    version="0.1.0",
    description=(
        "Describe one of your stored PNG images with the local vision model (Qwen4). Returns a "
        "short caption and object list; images labelled L3 or above are refused."
    ),
    input_schema=_closed(
        {
            "artifact_id": {"type": "string", "pattern": "^art-[0-9a-f]{32}$"},
            "task": {"type": "string", "enum": ["describe", "list_objects"]},
            "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
        },
        ["artifact_id"],
    ),
    output_schema=_closed(
        {
            "job_id": JOB_ID_SCHEMA,
            "state": STATE_SCHEMA,
            "attempts": {"type": "integer"},
            "waiting_for": WAITING_SCHEMA,
            "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
            "result": IMAGE_RESULT,
        },
        ["job_id", "state", "attempts"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

GENERATED_IMAGE_RESULT = _closed(
    {
        "artifact_id": {"type": "string", "pattern": "^art-[0-9a-f]{32}$"},
        "width": {"type": "integer"},
        "height": {"type": "integer"},
        "seed": {"type": "integer"},
    },
    ["artifact_id", "width", "height", "seed"],
)
_SIZE = {"type": "integer", "enum": [512, 576, 640, 704, 768]}
GENERATE_IMAGE = CapabilityDefinition(
    name="generate_image",
    version="0.1.0",
    description=(
        "Generate an image privately with the local ComfyUI (one reviewed template, Stable "
        "Diffusion 1.5). The image is stored as your private artifact; only its handle is returned."
    ),
    input_schema=_closed(
        {
            "prompt": {"type": "string", "minLength": 1, "maxLength": 500},
            "negative_prompt": {"type": "string", "maxLength": 300},
            "width": _SIZE,
            "height": _SIZE,
            "steps": {"type": "integer", "minimum": 1, "maximum": 40},
            "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647},
            "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
        },
        ["prompt"],
    ),
    output_schema=_closed(
        {
            "job_id": JOB_ID_SCHEMA,
            "state": STATE_SCHEMA,
            "attempts": {"type": "integer"},
            "waiting_for": WAITING_SCHEMA,
            "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
            "result": GENERATED_IMAGE_RESULT,
        },
        ["job_id", "state", "attempts"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
IMAGE_GENERATION_CAPABILITIES = (GENERATE_IMAGE,)

_OUTCOMES = [
    "succeeded", "POLICY_DENIED", "RELEASE_DENIED", "INVALID_SCHEMA", "TIMEOUT", "INTERNAL_ERROR",
    "APPROVAL_REQUIRED",
]  # fmt: skip
ASK_OUTCOMES = frozenset(_OUTCOMES)
ASK_INTENTS = frozenset({
    "private_aggregate", "capability_question", "document_question", "text_task",
    "image_question", "general_question", "out_of_scope", "not_permitted", "unavailable_now",
    # extended planner only (ADR-0058)
    "graph_question", "document_review", "video_task", "audio_task", "agent_task", "workflow_task",
})  # fmt: skip
ASK_STEP_RESULTS = ("search_documents", "answer_from_documents", "list_documents",
                    "generate_text", "analyze_image", "list_artifacts",
                    "query_knowledge_graph", "answer_from_graph", "list_collections",
                    "list_agents", "list_workflows")  # fmt: skip
ASK_MAX_RESULTS = 6
ASK_MAX_STEPS = 12
ASK_MAX_RELEASES = 12
ASK_MAX_LISTED = 64


def ask_result_schema(*step_outputs: dict[str, Any]) -> dict[str, Any]:
    """The ask result. ``results`` holds what planned document, text and image steps released,
    each in that tool's own result shape: the fixed text and image shapes, plus the document and
    listing shapes the gateway passes in (they live in modules that import this one)."""
    schema = _closed(
        {
            "intent": {
                "type": ["string", "null"],
                "enum": [*sorted(ASK_INTENTS), None],  # one list: ASK_INTENTS
            },
            "rejection": {"type": ["string", "null"], "maxLength": 64},
            "answer": {"type": ["string", "null"], "maxLength": 600},
            "grounded": {"type": "boolean"},
            "steps": {
                "type": "array",
                "maxItems": ASK_MAX_STEPS,
                "items": _closed(
                    {
                        "capability": {"type": "string", "maxLength": 64},
                        "outcome": {"type": "string", "enum": _OUTCOMES},
                    },
                    ["capability", "outcome"],
                ),
            },
            "releases": {
                "type": "array",
                "maxItems": ASK_MAX_RELEASES,
                "items": {
                    "oneOf": [COMPUTE_PRIVATELY.output_schema, COMPARE_PRIVATELY.output_schema]
                },
            },
            "pcad": _closed(
                {
                    "candidates": {"type": "integer", "minimum": 1},
                    "feasible": {"type": "integer", "minimum": 0},
                    "chosen": {"type": "string", "enum": ["planned", "predicate"]},
                },
                ["candidates", "feasible", "chosen"],
            ),
            "capabilities": {
                "type": "array",
                "maxItems": ASK_MAX_LISTED,
                "items": {"type": "string", "maxLength": 64},
            },
        },
        ["intent", "rejection", "answer", "grounded", "steps", "releases", "capabilities", "pcad"],
    )
    schema["properties"]["results"] = {
        "type": "array",
        "maxItems": ASK_MAX_RESULTS,
        "items": _closed(
            {"capability": {"type": "string", "enum": list(ASK_STEP_RESULTS)},
             "output": {"anyOf": [TEXT_RESULT, IMAGE_RESULT, *step_outputs]}},
            ["capability", "output"],
        ),
    }  # fmt: skip
    schema["properties"]["started"] = {
        "type": "array",
        "maxItems": 2,
        "items": _closed(
            {
                "capability": {"type": "string", "maxLength": 64},
                "state": {"type": "string", "enum": ["started", "needs_approval"]},
                "job_id": {"anyOf": [JOB_ID_SCHEMA, {"type": "null"}]},
                "review_id": {"type": ["string", "null"], "maxLength": 64},
            },
            ["capability", "state", "job_id", "review_id"],
        ),
    }  # long work this request started: ordinary jobs of the caller, never their results
    return schema


ASK_RESULT = ask_result_schema()


def ask_capability(result: dict[str, Any] | None = None) -> CapabilityDefinition:
    """The ask tool; the gateway passes the full result schema (with document results)."""
    return CapabilityDefinition(
        name="ask",
        version="0.1.0",
        description=(
            "Ask in plain words. A local model plans it; every step is authorized and released "
            "like a direct call; numbers in the answer are checked against released results. "
            "Waits up to wait_seconds, then poll get_job_status and get_job_result. A cold model "
            "can take 2 to 5 minutes to start."
        ),
        input_schema=_closed(
            {
                "request": {"type": "string", "minLength": 1, "maxLength": 2000},
                "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
                "idempotency_key": {"type": "string", "pattern": "^[A-Za-z0-9_-]{8,64}$"},
            },
            ["request"],
        ),
        output_schema=_closed(
            {
                "job_id": JOB_ID_SCHEMA,
                "state": STATE_SCHEMA,
                "attempts": {"type": "integer"},
                "waiting_for": WAITING_SCHEMA,
                "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
                "result": result or ASK_RESULT,
            },
            ["job_id", "state", "attempts"],
        ),
        side_effect=SideEffectClass.PRIVATE_WRITE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )


ASK = ask_capability()
"""Registered only when the planner app is configured (P4.5)."""

_AGENT_LABELS = ["L0", "L1", "L2", "L3", "L4"]
CHANGE_ID_SCHEMA: dict[str, Any] = {"type": "string", "pattern": "^chg-[0-9a-f]{32}$"}
_COMMIT = {"type": "string", "pattern": "^[0-9a-f]{40}([0-9a-f]{24})?$"}
_SHA256 = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
CODE_CHANGE: dict[str, Any] = _closed(
    {
        "change_id": CHANGE_ID_SCHEMA,
        "base_commit": _COMMIT,
        "diff_sha256": _SHA256,
        "artifact_id": {"type": "string", "pattern": "^art-[0-9a-f]{32}$"},
        "files": {"type": "integer", "minimum": 1},
        "added": {"type": "integer", "minimum": 0},
        "removed": {"type": "integer", "minimum": 0},
        "paths": {"type": "array", "maxItems": 100, "items": {"type": "string", "maxLength": 200}},
        "diff": {"type": ["string", "null"], "maxLength": 16000},
    },
    ["change_id", "base_commit", "diff_sha256", "artifact_id", "files", "added", "removed"],
)
"""A coder's proposed change (E3, ADR-0023). ``paths`` and ``diff`` only when releasable."""
APPLY_RESULT: dict[str, Any] = _closed(
    {
        "change_id": CHANGE_ID_SCHEMA,
        "repository": {"type": "string", "pattern": "^[a-z][a-z0-9_]{2,40}$"},
        "base_commit": _COMMIT,
        "branch": {"type": "string", "pattern": "^pel-coder/chg-[0-9a-f]{32}$"},
        "commit": _COMMIT,
        "files": {"type": "integer", "minimum": 1},
        "added": {"type": "integer", "minimum": 0},
        "removed": {"type": "integer", "minimum": 0},
    },
    ["change_id", "repository", "base_commit", "branch", "commit", "files", "added", "removed"],
)
AGENT_STOPPED = ["finished", "turn_limit", "time_limit", "denial_limit", "not_releasable"]
"""How an agent job ended (P7)."""

TEST_REPORT: dict[str, Any] = _closed(
    {
        "runs": {"type": "integer", "minimum": 0},
        "shown": {
            "type": "array",
            "maxItems": 5,
            "items": _closed(
                {
                    "step": {"type": "string", "pattern": "^c[0-9]{1,2}$"},
                    "outcome": {
                        "type": "string",
                        "enum": ["passed", "failed", "no_tests", "error", "timeout", "memory",
                                 "crashed"],
                    },
                    "tests_run": {"type": "integer", "minimum": 0},
                    "failures": {"type": "integer", "minimum": 0},
                    "errors": {"type": "integer", "minimum": 0},
                    "output": {"type": ["string", "null"], "maxLength": 2000},
                    "cut": {"type": "boolean"},
                    "removed": {"type": "integer", "minimum": 0},
                },
                ["step", "outcome", "tests_run", "failures", "errors", "output", "cut",
                 "removed"],
            ),
        },
    },
    ["runs", "shown"],
)  # fmt: skip
"""The coder's test runs as a person sees them (ADR-0057). ``output`` is null when the
repository's label may not leave the Spark."""
AGENT_RESULT: dict[str, Any] = _closed(
    {
        "profile": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,40}$"},
        "digest": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "answer": {"type": ["string", "null"], "maxLength": 800},
        "stopped": {"type": "string", "enum": AGENT_STOPPED},
        "label": {"type": "string", "enum": _AGENT_LABELS},
        "turns": {"type": "integer", "minimum": 0, "maximum": 24},
        "repository": {"type": "string", "pattern": "^[a-z][a-z0-9_]{2,40}$"},
        "copy": _closed(
            {
                "files": {"type": "integer", "minimum": 0},
                "left_out": {"type": "integer", "minimum": 0},
                "truncated": {"type": "boolean"},
            },
            ["files", "left_out", "truncated"],
        ),
        "change_status": {
            "type": "string",
            "enum": ["proposed", "unchanged", "too_large", "not_stored"],
        },
        "change": {"oneOf": [{"type": "null"}, CODE_CHANGE]},
        "tests": TEST_REPORT,
        "steps": {
            "type": "array",
            "maxItems": 24,
            "items": _closed(
                {
                    "id": {"type": "string", "pattern": "^c[0-9]{1,2}$"},
                    "tool": {"type": "string", "maxLength": 40},
                    # Codes include digits, e.g. COMPUTE_EXIT_1 (R38: found on the device).
                    "outcome": {"type": "string", "pattern": "^[A-Za-z0-9_]{1,48}$"},
                    "label": {"type": ["string", "null"], "enum": [*_AGENT_LABELS, None]},
                    "receipt_id": {"type": "string", "maxLength": 64},
                    "document_ids": {
                        "type": "array",
                        "maxItems": 10,
                        "items": {"type": "string", "pattern": "^doc-[0-9a-f]{32}$"},
                    },
                },
                ["id", "tool", "outcome", "label"],
            ),
        },
    },
    ["profile", "digest", "answer", "stopped", "label", "turns", "steps"],
)


def job_result_capability(
    *extra_results: dict[str, Any], ask: dict[str, Any] | None = None
) -> CapabilityDefinition:
    """``get_job_result``, declaring every result shape this gateway can return.

    Document and workflow results depend on what is enabled at start-up (the workflow shape lists
    the loaded templates' outputs), so the gateway passes them in; the fixed shapes are always
    listed. The gateway validates every result against this schema before it leaves (R06, R20).
    """
    return CapabilityDefinition(
        name="get_job_result",
        version="0.2.0",
        description="The result of one of your finished jobs.",
        input_schema=_JOB_REF,
        output_schema=_closed(
            {
                "job_id": JOB_ID_SCHEMA,
                "state": {"type": "string", "enum": [JobState.SUCCEEDED.value]},
                "result": {
                    "oneOf": [
                        _MOCK_RESULT,
                        TEXT_RESULT,
                        STRUCTURED_RESULT,
                        ask or ASK_RESULT,
                        IMAGE_RESULT,
                        GENERATED_IMAGE_RESULT,
                        AGENT_RESULT,
                        APPLY_RESULT,
                        *extra_results,
                    ]
                },
            },
            ["job_id", "state", "result"],
        ),
        side_effect=SideEffectClass.NONE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )


GET_JOB_RESULT = job_result_capability()


JOB_CAPABILITIES = (SUBMIT_MOCK_TASK, GET_JOB_STATUS, CANCEL_JOB, GET_JOB_RESULT)
"""Every job tool, the test one included (for references and schema checks)."""
TEST_ONLY_CAPABILITIES = frozenset({SUBMIT_MOCK_TASK.name})
"""Registered only when ``PEL_ENABLE_MOCK_JOBS`` is on (service tests and drills), never by a
production gateway (final stabilization)."""
INFERENCE_CAPABILITIES = (GENERATE_TEXT, GENERATE_STRUCTURED_OUTPUT)
VISION_CAPABILITIES = (ANALYZE_IMAGE,)
PLANNER_CAPABILITIES = (ASK,)
