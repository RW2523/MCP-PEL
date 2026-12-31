"""The inference backend tools (F2, ADR-0034).

``list_inference_backends`` and ``compare_inference_backends`` are read-only: what is registered,
whether it can run now (the lifecycle's own outlook, the same one the forecast uses) and what was
measured on this Spark. A caller sees a backend only if it backs a tool they may use, or if they
may run the suites on it; nothing about anyone's jobs or data is part of either answer.
``benchmark_model`` and ``evaluate_model`` queue the fixed synthetic suites as jobs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Annotated, Any, Literal

from pydantic import Field, JsonValue

from pel_core.adapters.lifecycle import LifecycleManager
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.inference.backends import (
    BACKENDS,
    TEXT_BACKENDS,
    Backend,
    load_measurements,
    measurement_info,
    select_text_backend,
)
from pel_core.jobs.backends import BENCHMARK_MODEL, EVALUATE_MODEL, SUITE_BACKENDS
from pel_core.schemas import Contract, TrustedContext

Payload = dict[str, JsonValue]
Permits = Callable[[TrustedContext, str], "bool | None"]

USED_BY: dict[str, tuple[str, ...]] = {
    "ollama-qwen4": ("generate_text", "generate_structured_output", "analyze_image",
                     "answer_from_documents",
                     "start_vision_session", "analyze_document", "analyze_video",
                     "build_knowledge_graph",
                     "answer_from_graph", "summarize_documents", "compare_documents"),
    "vllm-qwen4": ("ask", "run_agent"),
    "vllm-qwen36": ("ask", "run_agent"),
    "trtllm-qwen3-8b": ("generate_text",),
}  # fmt: skip
"""The tools each backend serves (``generate_text`` reaches TensorRT-LLM by preferring speed)."""


class _NoArguments(Contract):
    pass


class SuiteRequest(Contract):
    backend: Literal["ollama-qwen4", "trtllm-qwen3-8b"]
    """``SUITE_BACKENDS``; a test keeps the two equal."""
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 0


class BackendTools:
    def __init__(
        self,
        lifecycle: LifecycleManager,
        job_tools: JobTools | None,
        measurements: Mapping[str, Mapping[str, float]] | None = None,
    ) -> None:
        self._lifecycle = lifecycle
        self._jobs = job_tools
        self._measured = load_measurements() if measurements is None else measurements
        self._info = measurement_info()
        self._permits: Permits | None = None

    def bind(self, permits: Permits) -> None:
        self._permits = permits

    def _allowed(self, ctx: TrustedContext, name: str) -> bool:
        return self._permits is not None and self._permits(ctx, name) is True

    def _visible(self, ctx: TrustedContext) -> list[tuple[Backend, list[str]]]:
        suites = self._allowed(ctx, BENCHMARK_MODEL) or self._allowed(ctx, EVALUATE_MODEL)
        shown = []
        for entry in BACKENDS:
            if not self._lifecycle.has(entry.application):
                continue
            used = [t for t in USED_BY.get(entry.id, ()) if self._allowed(ctx, t)]
            if used or (suites and entry.id in SUITE_BACKENDS):
                shown.append((entry, used))
        return shown

    def list_inference_backends(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        listed: list[JsonValue] = []
        for entry, used in self._visible(ctx):
            state, reason = self._lifecycle.outlook(entry.application)
            support = self._lifecycle.adapter(entry.application).manifest().support
            listed.append({
                "id": entry.id, "engine": entry.engine, "model": entry.model,
                "precision": entry.precision, "role": entry.role, "support": support.value,
                "state": state if state in ("ready", "cold", "unavailable") else "unavailable",
                "reason": reason if reason.replace("_", "").isalnum() else "unknown",
                "structured_output": entry.structured, "used_by": list[JsonValue](used),
            })  # fmt: skip
        return {"backends": listed}

    def compare_inference_backends(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        visible = self._visible(ctx)
        rows: list[JsonValue] = []
        for entry, _ in visible:
            metrics = self._measured.get(entry.id, {})
            rows.append({
                "id": entry.id, "engine": entry.engine, "model": entry.model,
                "measured": bool(metrics), "metrics": dict[str, JsonValue](metrics),
            })  # fmt: skip
        choice = None
        if self._allowed(ctx, "generate_text"):
            available = frozenset(
                b.application for b, _ in visible if b.id in TEXT_BACKENDS
            )  # fmt: skip
            chosen = select_text_backend(
                "speed", self._lifecycle.outlook, available, self._measured
            )
            choice = None if chosen is None else chosen.id
        return {
            "measured_on": self._info.get("measured_on"),
            "suite": self._info.get("suite"),
            "speed_choice": choice,
            "backends": rows,
        }

    def _suite(self, ctx: TrustedContext, capability: str, arguments: Any) -> Payload:
        request = parse_arguments(SuiteRequest, arguments)
        if self._jobs is None:  # registered only with the job tools
            raise RuntimeError("suites need the job tools")
        return self._jobs.submit_job(
            ctx, capability, {"backend": request.backend}, request.wait_seconds
        )

    def benchmark_model(self, ctx: TrustedContext, arguments: Any) -> Payload:
        return self._suite(ctx, BENCHMARK_MODEL, arguments)

    def evaluate_model(self, ctx: TrustedContext, arguments: Any) -> Payload:
        return self._suite(ctx, EVALUATE_MODEL, arguments)
