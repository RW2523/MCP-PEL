"""Deterministic alert rules over a measured snapshot (E1.2, ADR-0020).

Each alert names its rule, severity, the reading it fired on and the threshold, in fixed wording.
A reading that is unavailable never fires a rule and is never treated as zero.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, Literal

from pel_core.system.telemetry import Reading

Severity = Literal["warning", "critical"]

MEMORY_WARNING = 0.10
MEMORY_CRITICAL = 0.05
"""Share of physical memory still available (unified: CPU and GPU together)."""
DISK_WARNING = 0.10
DISK_CRITICAL = 0.05
GPU_TEMP_WARNING = 85.0
GPU_TEMP_CRITICAL = 92.0
ZONE_TEMP_WARNING = 90.0
RESERVED_WARNING = 0.90
"""Share of (available + reserved) memory already reserved by MCP-PEL."""
STACK = ("mcp-pel-postgres", "mcp-pel-keycloak", "mcp-pel-qdrant")


@dataclass(frozen=True)
class Alert:
    rule: str
    severity: Severity
    message: str
    value: float | str | None = None
    threshold: float | None = None


def _value(reading: Any) -> float | None:
    if isinstance(reading, Reading) and reading.available and reading.value is not None:
        try:
            return float(reading.value)
        except (TypeError, ValueError):
            return None
    return None


def evaluate(
    snapshot: Mapping[str, Any],
    *,
    reserved_mib: int | None = None,
    apps: Iterable[Mapping[str, Any]] = (),
    incidents: Mapping[str, int] | None = None,
) -> list[Alert]:
    """Alerts for this snapshot, MCP-PEL's current reservations, its app states and the security
    incidents of the last 24 hours (each kind is a critical alert: a severe violation)."""
    alerts: list[Alert] = []
    memory = snapshot.get("memory", {})
    total, available = _value(memory.get("total")), _value(memory.get("available"))
    if total and available is not None:
        share = available / total
        if share < MEMORY_CRITICAL:
            alerts.append(Alert("memory_pressure", "critical",
                                "Less than 5% of unified memory is available.",
                                round(share * 100, 1), MEMORY_CRITICAL * 100))  # fmt: skip
        elif share < MEMORY_WARNING:
            alerts.append(Alert("memory_pressure", "warning",
                                "Less than 10% of unified memory is available.",
                                round(share * 100, 1), MEMORY_WARNING * 100))  # fmt: skip
    if available is not None and reserved_mib:
        held = reserved_mib / (available + reserved_mib)
        if held > RESERVED_WARNING:
            alerts.append(Alert("reservations_near_capacity", "warning",
                                "MCP-PEL's memory reservations are near what is available.",
                                round(held * 100, 1), RESERVED_WARNING * 100))  # fmt: skip
    storage = snapshot.get("storage", {})
    disk_total = _value(storage.get("filesystem_total"))
    disk_free = _value(storage.get("filesystem_available"))
    if disk_total and disk_free is not None:
        share = disk_free / disk_total
        if share < DISK_CRITICAL:
            alerts.append(Alert("disk_space", "critical", "Less than 5% of the disk is free.",
                                round(share * 100, 1), DISK_CRITICAL * 100))  # fmt: skip
        elif share < DISK_WARNING:
            alerts.append(Alert("disk_space", "warning", "Less than 10% of the disk is free.",
                                round(share * 100, 1), DISK_WARNING * 100))  # fmt: skip
    gpu_temp = _value(snapshot.get("gpu", {}).get("temperature.gpu"))
    if gpu_temp is not None:
        if gpu_temp >= GPU_TEMP_CRITICAL:
            alerts.append(Alert("gpu_temperature", "critical", "The GPU is very hot.",
                                gpu_temp, GPU_TEMP_CRITICAL))  # fmt: skip
        elif gpu_temp >= GPU_TEMP_WARNING:
            alerts.append(Alert("gpu_temperature", "warning", "The GPU is hot.",
                                gpu_temp, GPU_TEMP_WARNING))  # fmt: skip
    for name, reading in snapshot.get("thermal", {}).items():
        temp = _value(reading)
        if temp is not None and temp >= ZONE_TEMP_WARNING:
            alerts.append(Alert("thermal_zone", "warning", f"Sensor {name} is hot.",
                                temp, ZONE_TEMP_WARNING))  # fmt: skip
    containers = snapshot.get("containers")
    if isinstance(containers, list):
        by_name = {c.get("name"): c for c in containers}
        for name in STACK:
            row = by_name.get(name)
            if row is None or row.get("state") != "running":
                alerts.append(Alert("service_down", "critical", f"{name} is not running.",
                                    None if row is None else str(row.get("state"))))  # fmt: skip
            elif row.get("health") == "unhealthy":
                alerts.append(Alert("service_unhealthy", "critical", f"{name} is unhealthy."))
    for app in apps:
        if app.get("state") in ("failed", "incompatible"):
            alerts.append(Alert("app_unavailable", "warning",
                                f"{app.get('app_id')} is {app.get('state')}.",
                                str(app.get("state"))))  # fmt: skip
    for kind, count in sorted((incidents or {}).items()):
        if count > 0:
            alerts.append(Alert("security_incident", "critical",
                                f"severe violation in the last 24 hours: {kind} (job quarantined "
                                "where there was one)", value=count, threshold=0))  # fmt: skip
    return alerts


def as_dicts(alerts: Iterable[Alert]) -> list[dict[str, Any]]:
    return [asdict(alert) for alert in alerts]
