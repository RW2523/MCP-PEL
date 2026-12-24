"""The local inference backends and how one is chosen (F2, ADR-0034).

One reviewed list of every model server MCP-PEL can run text generation on, and one rule for
choosing among them. Nothing here starts a server or reads a prompt: the lifecycle manager says
whether a backend is ready, and ``deploy/inference/backend_measurements.json`` holds what was
measured on this Spark with ``tools/measure_backends.py`` (an operator step, reviewed like a lock
file). A caller never names a backend; it may ask for ``quality`` (the default, the model the
tool has always used) or ``speed``. Measurements only ever choose among backends that are allowed,
compatible and able to run now; they never admit anything.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pel_core.inference.suites import LONG_CONTEXT_PROMPT, SPEED_PROMPT

REPO = Path(__file__).resolve().parents[3]
MEASUREMENTS = REPO / "deploy" / "inference" / "backend_measurements.json"

Preference = Literal["quality", "speed"]
PREFERENCES: tuple[Preference, ...] = ("quality", "speed")


@dataclass(frozen=True)
class Backend:
    id: str
    application: str
    """The lifecycle application that serves it (one model per application)."""
    engine: str
    """``ollama``, ``vllm`` or ``tensorrt-llm``."""
    model: str
    precision: str
    text_operation: str
    """The adapter operation for plain text: ``ollama.chat`` or ``llm.chat``."""
    served_model: str
    """The name the server answers to (Ollama: its model tag)."""
    structured: bool
    """Whether it serves JSON-schema output (``llm.structured``)."""
    role: str
    """Why it exists: ``general`` (Ollama: text, vision, embeddings), ``planner``,
    ``planner_fallback`` or ``fast_text``."""


BACKENDS: tuple[Backend, ...] = (
    Backend("ollama-qwen4", "ollama", "ollama", "qwen4:35b-a3b", "Q4_K_M", "ollama.chat",
            "qwen4:35b-a3b", True, "general"),
    Backend("vllm-qwen4", "vllm-qwen4", "vllm", "Qwen4-35B-A3B-FP8", "FP8", "llm.chat",
            "qwen4-35b-a3b-fp8", True, "planner"),
    Backend("vllm-qwen36", "vllm-qwen36", "vllm", "Qwen3.6-35B-A3B-FP8", "FP8", "llm.chat",
            "qwen3.6-35b-a3b-fp8", True, "planner_fallback"),
    Backend("trtllm-qwen3-8b", "trtllm-qwen3-8b", "tensorrt-llm", "Qwen3-8B-FP8", "FP8",
            "llm.chat", "qwen3-8b-fp8", True, "fast_text"),
)  # fmt: skip

BACKEND_IDS = tuple(b.id for b in BACKENDS)
QUALITY_BACKEND = "ollama-qwen4"
"""``generate_text``'s model since P4.2; ``quality`` always means this one, never a smaller one."""

TEXT_BACKENDS = frozenset({"ollama-qwen4", "trtllm-qwen3-8b"})
"""Where ``generate_text`` may run. The vLLM planners are kept for planning (they need 76-82 GiB
and their own reviewed use); adding one here is a reviewed change with its executor grant."""

METRICS = (
    "cold_start_seconds", "first_token_seconds", "tokens_per_second", "end_to_end_seconds",
    "concurrent_tokens_per_second", "long_context_first_token_seconds", "memory_gib",
    "quality_score", "structured_valid_rate",
)  # fmt: skip
"""What ``tools/measure_backends.py`` records per backend; anything not measured is absent."""


def backend(backend_id: str) -> Backend | None:
    return next((b for b in BACKENDS if b.id == backend_id), None)


def by_application(application: str) -> Backend | None:
    return next((b for b in BACKENDS if b.application == application), None)


def load_measurements(path: Path = MEASUREMENTS) -> dict[str, dict[str, float]]:
    """The measured numbers per backend id, or nothing (a missing or malformed file measures
    nothing, so selection falls back to the reviewed default)."""
    try:
        document = json.loads(path.read_text())
        listed = document["backends"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(listed, dict):
        return {}
    measured: dict[str, dict[str, float]] = {}
    for backend_id, values in listed.items():
        if backend_id not in BACKEND_IDS or not isinstance(values, dict):
            continue
        measured[backend_id] = {
            k: float(v) for k, v in values.items()
            if k in METRICS and isinstance(v, int | float) and not isinstance(v, bool) and v >= 0
        }  # fmt: skip
    return measured


def measurement_info(path: Path = MEASUREMENTS) -> dict[str, Any]:
    """When and how the numbers were measured (for the comparison tool)."""
    try:
        document = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    keep = ("measured_on", "suite", "hardware")
    return {k: str(document[k])[:120] for k in keep if isinstance(document.get(k), str)}


Outlook = Callable[[str], tuple[str, str]]
"""Application id -> (``ready`` | ``cold`` | ``unavailable``, reason), from the lifecycle."""


SHORT_PROMPT_CHARS = len(SPEED_PROMPT)
LONG_PROMPT_CHARS = len(LONG_CONTEXT_PROMPT)
"""The suites' two prompts, by length: the first token is interpolated between them."""


def estimated_seconds(
    measured: Mapping[str, float], prompt_chars: int, max_tokens: int
) -> float | None:
    """How long one generation should take on a backend, from what was measured: the time to the
    first token (interpolated between the short and the long prompt by the prompt's length),
    plus the output budget at the measured decode speed. None without the measurements."""
    first = measured.get("first_token_seconds")
    rate = measured.get("tokens_per_second")
    if first is None or rate is None or rate <= 0:
        return None
    long = measured.get("long_context_first_token_seconds")
    if long is not None and prompt_chars > SHORT_PROMPT_CHARS:
        share = (prompt_chars - SHORT_PROMPT_CHARS) / (LONG_PROMPT_CHARS - SHORT_PROMPT_CHARS)
        first += (long - first) * share
    return first + max_tokens / rate


def select_text_backend(
    preference: Preference,
    outlook: Outlook,
    available: frozenset[str],
    measured: Mapping[str, Mapping[str, float]],
    *,
    prompt_chars: int = 0,
    max_tokens: int = 512,
) -> Backend | None:
    """The backend ``generate_text`` runs on, or None when none can run now.

    - ``quality``: the reviewed default model only (no silent swap to a smaller model).
    - ``speed``: among the text backends that are registered (``available``) and not
      ``unavailable``, a ready one before a cold one (a cold start costs minutes), then the
      shortest estimated time for this prompt and output budget, then the reviewed order. A
      backend not measured on this Spark is not chosen for speed: nothing says it is faster.
      (Measured 2026-12-24: Qwen4 on Ollama decodes 3x faster than Qwen3-8B on TensorRT-LLM,
      which reaches the first token of a long prompt 3x sooner; so the answer depends on the job.)
    """
    if preference == "quality":
        chosen = backend(QUALITY_BACKEND)
        if chosen is None or chosen.application not in available:
            return None
        return None if outlook(chosen.application)[0] == "unavailable" else chosen
    ranked: list[tuple[int, float, int, Backend]] = []
    for order, entry in enumerate(BACKENDS):
        if entry.id not in TEXT_BACKENDS or entry.application not in available:
            continue
        seconds = estimated_seconds(measured.get(entry.id, {}), prompt_chars, max_tokens)
        if seconds is None:
            continue
        state = outlook(entry.application)[0]
        if state == "unavailable":
            continue
        ranked.append((0 if state == "ready" else 1, seconds, order, entry))
    return min(ranked, key=lambda r: r[:3])[3] if ranked else None
