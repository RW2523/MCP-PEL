"""The inference backend tools (F2, ADR-0034): list and compare the local backends (read-only),
and run the fixed benchmark or evaluation suite on one (jobs)."""

from __future__ import annotations

from typing import Any

from pel_core.inference.backends import BACKEND_IDS, METRICS
from pel_core.jobs.backends import SUITE_BACKENDS
from pel_core.registry.analysis import _job_output
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

_CODE = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"}
_NAME = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"}
_METRICS = _closed({k: {"type": "number", "minimum": 0} for k in METRICS}, [])
NO_ARGUMENTS = _closed({}, [])

_BACKEND = _closed(
    {
        "id": {"type": "string", "enum": list(BACKEND_IDS)},
        "engine": {"type": "string", "enum": ["ollama", "vllm", "tensorrt-llm"]},
        "model": _NAME,
        "precision": _NAME,
        "role": {"type": "string",
                 "enum": ["general", "planner", "planner_fallback", "fast_text"]},
        "support": {"type": "string", "enum": ["proposed", "mock-tested", "device-verified",
                                               "unsupported", "deferred"]},
        "state": {"type": "string", "enum": ["ready", "cold", "unavailable"]},
        "reason": _CODE,
        "structured_output": {"type": "boolean"},
        "used_by": {"type": "array", "maxItems": 32, "items": _CODE},
    },
    ["id", "engine", "model", "precision", "role", "support", "state", "reason",
     "structured_output", "used_by"],
)  # fmt: skip

LIST_INFERENCE_BACKENDS = CapabilityDefinition(
    name="list_inference_backends",
    version="0.1.0",
    description=(
        "The local inference backends on this Spark (Ollama, vLLM, TensorRT-LLM): engine, model, "
        "precision, support label and whether each is ready, would cold-start or cannot run now."
    ),
    input_schema=NO_ARGUMENTS,
    output_schema=_closed(
        {"backends": {"type": "array", "maxItems": 8, "items": _BACKEND}}, ["backends"]
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

COMPARE_INFERENCE_BACKENDS = CapabilityDefinition(
    name="compare_inference_backends",
    version="0.1.0",
    description=(
        "Measured speed and quality of the local backends on this Spark (time to first token, "
        "tokens per second, concurrency, long context, memory, cold start, fixed-suite scores), "
        "and which one generate_text's speed preference would pick now for a short prompt."
    ),
    input_schema=NO_ARGUMENTS,
    output_schema=_closed(
        {
            "measured_on": {"type": ["string", "null"], "maxLength": 32},
            "suite": {"type": ["string", "null"], "maxLength": 64},
            "speed_choice": {"type": ["string", "null"], "enum": [*BACKEND_IDS, None]},
            "backends": {
                "type": "array",
                "maxItems": 8,
                "items": _closed(
                    {
                        "id": {"type": "string", "enum": list(BACKEND_IDS)},
                        "engine": {"type": "string", "enum": ["ollama", "vllm", "tensorrt-llm"]},
                        "model": _NAME,
                        "measured": {"type": "boolean"},
                        "metrics": _METRICS,
                    },
                    ["id", "engine", "model", "measured", "metrics"],
                ),
            },
        },
        ["measured_on", "suite", "speed_choice", "backends"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

SUITE_RESULT = _closed(
    {
        "backend": {"type": "string", "enum": list(SUITE_BACKENDS)},
        "engine": {"type": "string", "enum": ["ollama", "vllm", "tensorrt-llm"]},
        "model": _NAME,
        "suite": {"type": "string", "maxLength": 64},
        "metrics": _METRICS,
    },
    ["backend", "engine", "model", "suite", "metrics"],
)

_SUITE_INPUT = _closed(
    {
        "backend": {"type": "string", "enum": list(SUITE_BACKENDS)},
        "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
    },
    ["backend"],
)


def _suite(name: str, description: str) -> CapabilityDefinition:
    result: dict[str, Any] = _job_output(SUITE_RESULT)
    return CapabilityDefinition(
        name=name,
        version="0.1.0",
        description=description,
        input_schema=_SUITE_INPUT,
        output_schema=result,
        side_effect=SideEffectClass.PRIVATE_WRITE,
        release_formats=frozenset({ReleaseFormat.SUMMARY}),
    )


BENCHMARK_MODEL = _suite(
    "benchmark_model",
    "Run MCP-PEL's fixed synthetic speed benchmark on one local backend (time to first token, "
    "tokens per second, end to end, 4 at once, long context), as MCP-PEL serves it. May start "
    "the backend (minutes). Poll get_job_status, then get_job_result.",
)
EVALUATE_MODEL = _suite(
    "evaluate_model",
    "Run MCP-PEL's fixed synthetic quality suite on one local backend: 12 questions with one "
    "exact answer (one carries an injected instruction) and 3 JSON-schema answers. May start "
    "the backend. Poll get_job_status, then get_job_result.",
)

BACKEND_CAPABILITIES = (LIST_INFERENCE_BACKENDS, COMPARE_INFERENCE_BACKENDS)
SUITE_CAPABILITIES = (BENCHMARK_MODEL, EVALUATE_MODEL)
