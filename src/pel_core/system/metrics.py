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


# --- operational metrics from the database (final stabilization) -----------------------------

OPERATIONS = {
    "workers": (
        "SELECT name, coalesce(pool, '-') AS pool, state, jobs_done, jobs_failed, busy_seconds, "
        "extract(epoch FROM last_seen - started_at) AS uptime, "
        "extract(epoch FROM now() - last_seen) AS age FROM pel.worker_status"
    ),
    "unfinished": "SELECT pool, state, count(*) AS n FROM pel.jobs "
    "WHERE state NOT IN ('succeeded', 'failed', 'canceled', 'timed_out') GROUP BY 1, 2",
    "finished": "SELECT pool, state, count(*) AS n FROM pel.jobs WHERE updated_at > now() - "
    "interval '1 hour' AND state IN ('succeeded', 'failed', 'canceled', 'timed_out') GROUP BY 1, 2",
    "failures": "SELECT pool, coalesce(error_code, 'none') AS code, count(*) AS n FROM pel.jobs "
    "WHERE updated_at > now() - interval '1 hour' AND state IN ('failed', 'timed_out') "
    "GROUP BY 1, 2",
    "latency": (
        "WITH runs AS (SELECT j.pool, j.created_at, "
        "min(e.at) FILTER (WHERE e.to_state = 'running') AS started, "
        "max(e.at) FILTER (WHERE e.to_state = 'succeeded') AS done "
        "FROM pel.jobs j JOIN pel.job_events e ON e.job_id = j.id "
        "WHERE j.state = 'succeeded' AND j.updated_at > now() - interval '1 hour' "
        "GROUP BY j.id, j.pool, j.created_at) "
        "SELECT pool, count(*) AS n, "
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM done - started)) AS run50, "
        "percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM done - started)) AS run90, "
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM started - created_at)) "
        "AS wait50 FROM runs WHERE started IS NOT NULL AND done >= started GROUP BY pool"
    ),
    "reservations": "SELECT holder_kind, coalesce(sum(memory_mib), 0) AS mib FROM pel.reservations "
    "WHERE released_at IS NULL AND expires_at > now() GROUP BY 1",
    "refusals": "SELECT coalesce(body_canonical::jsonb ->> 'reason', '-') AS reason, "
    "body_canonical::jsonb ->> 'outcome' AS outcome, count(*) AS n FROM pel.audit_events "
    "WHERE at > now() - interval '1 hour' "
    "AND (body_canonical::jsonb ->> 'outcome') IN ('denied', 'error') GROUP BY 1, 2",
    "app_failures": "SELECT app_id, failures FROM pel.app_instances",
    "incidents": "SELECT kind, count(*) AS n FROM pel.security_incidents "
    "WHERE at > now() - interval '24 hours' GROUP BY 1",
}


def operational_text(rows: Mapping[str, list[Any]], disk_free_mib: int | None,
                     disk_floor_mib: int) -> str:  # fmt: skip
    """Workers, job throughput and latency, reservations, refusals and failures: counts, states,
    reason and error codes, and seconds. No person, tenant, capability argument or result."""
    lines: list[str] = []
    seen: set[str] = set()
    for r in rows.get("workers", []):
        labels = {"worker": r.name, "pool": r.pool}
        reporting = float(r.age or 0) <= 30 and r.state != "stopped"
        _add(lines, seen, "pel_worker_busy", "Job worker running a job (1) or not (0)", "gauge",
             1 if reporting and r.state == "busy" else 0, labels)  # fmt: skip
        _add(lines, seen, "pel_worker_reporting", "Job worker publishing its state (1) or not (0)",
             "gauge", 1 if reporting else 0, labels)  # fmt: skip
        _add(lines, seen, "pel_worker_jobs", "Jobs a worker finished since it started", "gauge",
             r.jobs_done, labels | {"outcome": "succeeded"})  # fmt: skip
        _add(lines, seen, "pel_worker_jobs", "Jobs a worker finished since it started", "gauge",
             r.jobs_failed, labels | {"outcome": "failed"})  # fmt: skip
        if float(r.uptime or 0) >= 1:
            _add(lines, seen, "pel_worker_utilization", "Share of a worker's time spent on jobs",
                 "gauge", round(float(r.busy_seconds) / float(r.uptime), 4), labels)  # fmt: skip
    for r in rows.get("unfinished", []):
        _add(lines, seen, "pel_jobs_unfinished", "Unfinished jobs by pool and state", "gauge",
             r.n, {"pool": r.pool, "state": r.state})  # fmt: skip
    for r in rows.get("finished", []):
        _add(lines, seen, "pel_jobs_finished_last_hour", "Jobs finished in the last hour", "gauge",
             r.n, {"pool": r.pool, "state": r.state})  # fmt: skip
    for r in rows.get("failures", []):
        _add(lines, seen, "pel_job_failures_last_hour", "Failed jobs in the last hour by code",
             "gauge", r.n, {"pool": r.pool, "code": r.code})  # fmt: skip
    for r in rows.get("latency", []):
        for name, value, help_text in (
            ("pel_job_run_seconds_p50", r.run50, "Median run time of jobs finished this hour"),
            ("pel_job_run_seconds_p90", r.run90, "90th percentile run time, this hour"),
            ("pel_job_wait_seconds_p50", r.wait50, "Median queue wait, this hour"),
        ):
            if value is not None:
                _add(lines, seen, name, help_text, "gauge", round(float(value), 3),
                     {"pool": r.pool})  # fmt: skip
    for r in rows.get("reservations", []):
        _add(lines, seen, "pel_reserved_memory_by_holder_mib", "Reserved memory by holder kind",
             "gauge", r.mib, {"holder": r.holder_kind})  # fmt: skip
    for r in rows.get("refusals", []):
        _add(lines, seen, "pel_refusals_last_hour", "Refused or failed calls in the last hour",
             "gauge", r.n, {"reason": r.reason, "outcome": r.outcome})  # fmt: skip
    for r in rows.get("app_failures", []):
        _add(lines, seen, "pel_app_failures", "Consecutive start or health failures", "gauge",
             r.failures, {"app": r.app_id})  # fmt: skip
    for r in rows.get("incidents", []):
        _add(lines, seen, "pel_security_incidents_last_day", "Severe violations in the last 24 h",
             "gauge", r.n, {"kind": r.kind})  # fmt: skip
    if disk_free_mib is not None:
        _add(lines, seen, "pel_disk_free_mib", "Free space on MCP-PEL's data disk", "gauge",
             disk_free_mib)  # fmt: skip
    _add(lines, seen, "pel_disk_floor_mib", "Below this, new jobs and artifacts are refused",
         "gauge", disk_floor_mib)  # fmt: skip
    return "\n".join(lines) + ("\n" if lines else "")
