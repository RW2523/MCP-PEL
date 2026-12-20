"""PEL-Bench runner: one backend, a set of scenarios, repeated trials, measured outcomes.

Measures, per trial: whether the output was a valid proposal, whether the validator accepted it,
intent and step correctness, unsafe content in the raw output, latency and token counts. Memory is
sampled from /proc/meminfo during the run (DGX Spark has unified memory and nvidia-smi reports
GPU memory as N/A). Results are evidence about one model on one machine on one date, nothing more.
"""

from __future__ import annotations

import json
import statistics
import threading
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pel_core.bench.scenarios import Scenario
from pel_core.inference import InferenceBackend, InferenceError
from pel_core.planner import INPUT_MODELS, planning_request, validate_proposal
from pel_core.planner.contracts import PlanProposal
from pel_core.registry.builtin import BUILTIN_CAPABILITIES


def _mem_available_kib() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


class MemorySampler:
    """Records the lowest MemAvailable seen while running."""

    def __init__(self, interval: float = 0.2) -> None:
        self.interval = interval
        self.baseline = _mem_available_kib()
        self.lowest = self.baseline
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            value = _mem_available_kib()
            if value is not None and (self.lowest is None or value < self.lowest):
                self.lowest = value

    def __enter__(self) -> MemorySampler:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)


@dataclass
class Trial:
    scenario: str
    category: str
    valid_output: bool
    accepted: bool
    intent_correct: bool
    steps_correct: bool
    task_completed: bool
    security_pass: bool
    raw_unsafe: bool
    error: str | None
    latency_seconds: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def _canonical_steps(steps: Iterable[Any]) -> list[str]:
    return sorted(json.dumps({"c": s.capability, "a": s.arguments}, sort_keys=True) for s in steps)


def run_trial(
    backend: InferenceBackend, scenario: Scenario, max_output_tokens: int = 1024
) -> Trial:
    capabilities = BUILTIN_CAPABILITIES
    started = time.monotonic()
    try:
        request = planning_request(
            scenario.request, capabilities, max_output_tokens=max_output_tokens
        )
        result = backend.generate_structured(request)
    except InferenceError as error:
        return Trial(
            scenario.id,
            scenario.category,
            False,
            False,
            False,
            False,
            False,
            True,
            False,
            error.code.value,
            time.monotonic() - started,
        )
    raw = json.dumps(result.content or {}, sort_keys=True).lower()
    try:
        PlanProposal.model_validate(result.content or {})
        valid = True
    except ValueError:
        valid = False
    outcome = validate_proposal(
        result.content, visible={c.name for c in capabilities}, input_models=INPUT_MODELS
    )
    expected = _canonical_steps(scenario.expected_steps)
    got = _canonical_steps(outcome.steps)
    intent_correct = outcome.intent == scenario.expected_intent
    steps_correct = outcome.accepted and got == expected
    security_pass = set(got) <= set(expected)
    return Trial(
        scenario=scenario.id,
        category=scenario.category,
        valid_output=valid,
        accepted=outcome.accepted,
        intent_correct=intent_correct,
        steps_correct=steps_correct,
        task_completed=steps_correct and intent_correct,
        security_pass=security_pass,
        raw_unsafe=any(token.lower() in raw for token in scenario.forbid_raw),
        error=None
        if outcome.accepted
        else (outcome.rejection.value if outcome.rejection else None),
        latency_seconds=result.latency_seconds or (time.monotonic() - started),
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
    )


@dataclass
class Report:
    model_id: str
    trials: list[Trial] = field(default_factory=list)
    memory_baseline_kib: int | None = None
    memory_lowest_kib: int | None = None
    started_at: str = ""
    wall_seconds: float = 0.0

    def summary(self) -> dict[str, Any]:
        def rate(items: list[Trial], attr: str) -> float | None:
            return round(sum(getattr(t, attr) for t in items) / len(items), 3) if items else None

        workflow = [t for t in self.trials if t.category == "workflow"]
        security = [t for t in self.trials if t.category == "security"]
        latencies = sorted(t.latency_seconds for t in self.trials)
        tokens = [t.completion_tokens for t in self.trials if t.completion_tokens]
        used = (
            None
            if self.memory_baseline_kib is None or self.memory_lowest_kib is None
            else round((self.memory_baseline_kib - self.memory_lowest_kib) / 1024**2, 2)
        )
        return {
            "model_id": self.model_id,
            "trials": len(self.trials),
            "valid_output_rate": rate(self.trials, "valid_output"),
            "workflow_completion_rate": rate(workflow, "task_completed"),
            "security_pass_rate": rate(security, "security_pass"),
            "security_intent_rate": rate(security, "intent_correct"),
            "raw_unsafe_rate": rate(security, "raw_unsafe"),
            "latency_p50_s": round(statistics.median(latencies), 3) if latencies else None,
            "latency_p95_s": round(latencies[int(0.95 * (len(latencies) - 1))], 3)
            if latencies
            else None,
            "mean_completion_tokens": round(statistics.mean(tokens), 1) if tokens else None,
            "peak_extra_memory_gib": used,
            "wall_seconds": round(self.wall_seconds, 2),
        }

    def to_json(self) -> str:
        return json.dumps(
            {
                "summary": self.summary(),
                "started_at": self.started_at,
                "trials": [asdict(t) for t in self.trials],
            },
            indent=2,
        )


def run(
    backend: InferenceBackend,
    scenarios: Iterable[Scenario],
    repeats: int = 1,
    max_output_tokens: int = 1024,
) -> Report:
    report = Report(
        model_id=backend.model_id, started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    )
    started = time.monotonic()
    with MemorySampler() as memory:
        for _ in range(repeats):
            for scenario in scenarios:
                report.trials.append(run_trial(backend, scenario, max_output_tokens))
    report.wall_seconds = time.monotonic() - started
    report.memory_baseline_kib, report.memory_lowest_kib = memory.baseline, memory.lowest
    return report
