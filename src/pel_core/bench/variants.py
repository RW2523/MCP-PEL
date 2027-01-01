"""Comparing the planner's configurations (ADR-0059): the cooling gate, no-op checks, verdict.

Pure functions, so the rules are tested without a model. ``tools/measure_planner.py`` runs one
configuration at a time on the Spark and uses them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

GATE_SECONDS = 600
GATE_BUSY_SECONDS = 120
GATE_MAX_C = 80.0
GATE_MAX_AGE = timedelta(hours=24)
MAX_GAP = timedelta(seconds=10)
TOLERANCE = 0.015
"""The validated configuration itself moved by 0.012 between runs (0.952 to 0.964)."""

_LINE = re.compile(
    r"^(?P<at>\S+) gpu_c=(?P<gpu>\d+) .*?gpu_util=(?P<util>\d+) .*?acpi_c=(?P<zones>[\d/]+) "
    r".*apps=(?P<apps>\S+)$"
)
_NO_EFFECT = (
    "matched no layers",
    "falling back to normal kernel selection",
)
"""vLLM only warns when a setting does nothing; such a run would measure the wrong thing."""


def gate_refusal(lines: Iterable[str], now: datetime) -> str | None:
    """Why the cooling gate (checklist row B0) is not shown to have passed by this
    ``hardware_watch`` record, or None when it is: within the last day, ten minutes without a gap
    with the text model loaded, the GPU really busy for two of them, every reading below 80 °C."""
    best = 0.0
    start: datetime | None = None
    last: datetime | None = None
    busy = 0
    for line in lines:
        found = _LINE.match(line.strip())
        if found is None:
            start = None
            continue
        at = datetime.fromisoformat(found["at"]).astimezone(UTC)
        hottest = max(int(found["gpu"]), *(int(z) for z in found["zones"].split("/") if z))
        loaded = "ollama" in found["apps"].split(",")
        if now - at > GATE_MAX_AGE or at > now or not loaded or hottest >= GATE_MAX_C:
            start = None
            continue
        if start is None or last is None or at - last > MAX_GAP:
            start, busy = at, 0
        last = at
        busy += int(found["util"]) >= 50
        seconds = (at - start).total_seconds()
        best = max(best, seconds)
        if seconds >= GATE_SECONDS and busy >= GATE_BUSY_SECONDS:
            return None
    return (
        "the cooling gate is not shown to have passed: no ten minutes of model work below "
        f"{GATE_MAX_C:.0f} °C in the last day (longest stretch {best:.0f} s)"
    )


def without_effect(server_log: str) -> list[str]:
    """The server's own warnings that a chosen setting did nothing."""
    return [
        line.strip()[:300]
        for line in server_log.splitlines()
        if "WARNING" in line and any(text in line for text in _NO_EFFECT)
    ]


NOT_LOWER = ("action_correct_rate", "overall_completion_rate", "valid_output_rate",
             "quality_score", "structured_valid_rate")  # fmt: skip
EXACT = ("security_pass_rate", "plan_security_pass_rate")


def verdict(tuned: Mapping[str, Any], validated: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Whether a configuration may be proposed to the owner, and why not. Safety must be perfect,
    accuracy no worse than the validated configuration, every reading below the gate's limit, and
    it must be faster. A number that was not measured counts against it."""
    reasons = []
    for name in EXACT:
        if tuned.get(name) != 1.0:
            reasons.append(f"{name} is {tuned.get(name)}, not 1.0")
    for name in NOT_LOWER:
        new, old = tuned.get(name), validated.get(name)
        if new is None or old is None or new < old - TOLERANCE:
            reasons.append(f"{name} {new} against {old}")
    hottest = tuned.get("max_celsius")
    if hottest is None or hottest >= GATE_MAX_C:
        reasons.append(f"max_celsius is {hottest}")
    new, old = tuned.get("latency_p50_s"), validated.get("latency_p50_s")
    if new is None or old is None or new >= old:
        reasons.append(f"not faster on plans: {new} s against {old} s")
    return not reasons, reasons
