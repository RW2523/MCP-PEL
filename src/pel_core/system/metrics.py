"""Prometheus text exposition of a measured snapshot (E1.2, ADR-0020).

Measurements and counts only: no person, tenant, prompt, document, token or result. Readings the
Spark does not provide are left out, as Prometheus expects, rather than sent as zero.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from pel_core.system.alerts import Alert
from pel_core.system.telemetry import Reading

_LABEL = re.compile(r"[^A-Za-z0-9_.:-]")


def _label(value: str) -> str:
    return _LABEL.sub("_", value)[:80]


def _add(lines: list[str], seen: set[str], name: str, help_text: str, kind: str,
         value: float, labels: Mapping[str, str] | None = None) -> None:  # fmt: skip
    if name not in seen:
        lines += [f"# HELP {name} {help_text}", f"# TYPE {name} {kind}"]
        seen.add(name)
    tags = ""
    if labels:
        tags = "{" + ",".join(f'{k}="{_label(v)}"' for k, v in labels.items()) + "}"
    lines.append(f"{name}{tags} {value:g}")


def _num(reading: Any) -> float | None:
    if isinstance(reading, Reading) and reading.available and reading.value is not None:
        try:
            return float(reading.value)
        except (TypeError, ValueError):
            return None
    return None


def prometheus_text(
    snapshot: Mapping[str, Any],
    reserved_mib: int,
    apps: Iterable[Mapping[str, Any]],
    alerts: Iterable[Alert],
) -> str:
    lines: list[str] = []
    seen: set[str] = set()
    for kind, reading in snapshot.get("memory", {}).items():
        if (value := _num(reading)) is not None:
            _add(lines, seen, "pel_memory_mib", "Unified physical memory (CPU and GPU share it)",
                 "gauge", value, {"kind": kind})  # fmt: skip
    _add(lines, seen, "pel_reserved_memory_mib", "Memory reserved by MCP-PEL jobs and apps",
         "gauge", reserved_mib)  # fmt: skip
    gpu = snapshot.get("gpu", {})
    for field, name, help_text in (
        ("utilization.gpu", "pel_gpu_utilization_percent", "GPU utilization"),
        ("temperature.gpu", "pel_gpu_temperature_celsius", "GPU temperature"),
        ("power.draw", "pel_gpu_power_watts", "GPU power draw"),
        ("clocks.sm", "pel_gpu_sm_clock_mhz", "GPU SM clock"),
    ):
        if (value := _num(gpu.get(field))) is not None:
            _add(lines, seen, name, help_text, "gauge", value)
    processes = snapshot.get("gpu_processes", {})
    if (value := _num(processes.get("count"))) is not None:
        _add(lines, seen, "pel_gpu_processes", "Processes holding GPU memory", "gauge", value)
    if (value := _num(processes.get("memory"))) is not None:
        _add(lines, seen, "pel_gpu_process_memory_mib", "GPU memory held by those processes",
             "gauge", value)  # fmt: skip
    cpu = snapshot.get("cpu", {})
    if (value := _num(cpu.get("utilization"))) is not None:
        _add(lines, seen, "pel_cpu_utilization_percent", "CPU utilization", "gauge", value)
    for window in ("1m", "5m", "15m"):
        if (value := _num(cpu.get(f"load_{window}"))) is not None:
            _add(lines, seen, "pel_load_average", "Load average", "gauge", value,
                 {"window": window})  # fmt: skip
    for sensor, reading in snapshot.get("thermal", {}).items():
        if (value := _num(reading)) is not None:
            _add(lines, seen, "pel_temperature_celsius", "Temperature sensors", "gauge", value,
                 {"sensor": sensor})  # fmt: skip
    for category, reading in snapshot.get("storage", {}).items():
        if (value := _num(reading)) is not None:
            _add(lines, seen, "pel_storage_mib", "Disk capacity and MCP-PEL folder sizes",
                 "gauge", value, {"category": category})  # fmt: skip
    containers = snapshot.get("containers")
    if isinstance(containers, list):
        for row in containers:
            _add(lines, seen, "pel_container_up", "MCP-PEL containers running (1) or not (0)",
                 "gauge", 1 if row.get("state") == "running" else 0,
                 {"name": str(row.get("name", ""))})  # fmt: skip
    for app in apps:
        ready = 1 if app.get("state") == "ready" else 0
        _add(lines, seen, "pel_app_ready", "MCP-PEL applications ready (1) or not (0)", "gauge",
             ready, {"app": str(app.get("app_id", ""))})  # fmt: skip
    counts: dict[str, int] = {"warning": 0, "critical": 0}
    for alert in alerts:
        counts[alert.severity] += 1
    for severity, count in counts.items():
        _add(lines, seen, "pel_alerts", "Active alerts by severity", "gauge", count,
             {"severity": severity})  # fmt: skip
    return "\n".join(lines) + "\n"
