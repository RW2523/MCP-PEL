"""E1.2: alert rules fire on measured readings only, and metrics carry measurements only."""

from __future__ import annotations

from typing import Any

import pytest

from pel_core.system import Reading
from pel_core.system.alerts import evaluate
from pel_core.system.metrics import prometheus_text

R = Reading


def snapshot(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "memory": {"total": R(124_000, "MiB", "t"), "available": R(100_000, "MiB", "t")},
        "storage": {"filesystem_total": R(1_000_000, "MiB", "t"),
                    "filesystem_available": R(500_000, "MiB", "t")},
        "gpu": {"temperature.gpu": R(56.0, "C", "t"), "utilization.gpu": R(3.0, "%", "t"),
                "memory.total": R.missing("MiB", "t", "unified")},
        "thermal": {"thermal_zone0:acpitz": R(58.0, "C", "t")},
        "containers": [{"name": n, "state": "running", "health": "healthy"} for n in
                       ("mcp-pel-postgres", "mcp-pel-keycloak", "mcp-pel-qdrant")],
    }  # fmt: skip
    for key, value in overrides.items():
        base[key] = {**base[key], **value} if isinstance(value, dict) else value
    return base


def rules(alerts: list[Any]) -> list[tuple[str, str]]:
    return [(a.rule, a.severity) for a in alerts]


def test_a_healthy_spark_raises_nothing() -> None:
    assert evaluate(snapshot()) == []


@pytest.mark.parametrize(
    ("available", "expected"),
    [(13_000, []), (9_000, [("memory_pressure", "warning")]),
     (5_000, [("memory_pressure", "critical")])],
)  # fmt: skip
def test_memory_pressure_on_the_unified_pool(available: int, expected: list[Any]) -> None:
    found = evaluate(snapshot(memory={"available": R(available, "MiB", "t")}))
    assert rules(found) == expected


def test_disk_gpu_heat_services_and_apps() -> None:
    found = evaluate(
        snapshot(
            storage={"filesystem_available": R(30_000, "MiB", "t")},
            gpu={"temperature.gpu": R(93.0, "C", "t")},
            containers=[{"name": "mcp-pel-postgres", "state": "exited", "health": "none"}],
        ),
        apps=[{"app_id": "comfyui", "state": "failed"}, {"app_id": "ollama", "state": "ready"}],
        reserved_mib=950_000,  # 90.5% of available + reserved
    )
    got = rules(found)
    assert ("disk_space", "critical") in got
    assert ("gpu_temperature", "critical") in got
    assert ("service_down", "critical") in got  # postgres exited; keycloak and qdrant missing
    assert ("app_unavailable", "warning") in got
    assert ("reservations_near_capacity", "warning") in got


def test_an_unavailable_reading_never_fires_or_counts_as_zero() -> None:
    found = evaluate(snapshot(memory={"available": R.missing("MiB", "t", "unreadable")},
                              gpu={"temperature.gpu": R.missing("C", "t", "no smi")}))  # fmt: skip
    assert found == []


def test_metrics_carry_measurements_and_omit_unavailable_readings() -> None:
    text = prometheus_text(snapshot(), 2048, [{"app_id": "ollama", "state": "ready"}], [])
    assert 'pel_memory_mib{kind="available"} 100000' in text
    assert "pel_reserved_memory_mib 2048" in text
    assert "pel_gpu_temperature_celsius 56" in text
    assert 'pel_app_ready{app="ollama"} 1' in text
    assert "memory.total" not in text  # unavailable: left out, not sent as zero
    for forbidden in ("tenant", "user", "prompt", "token", "grant", "salary"):
        assert forbidden not in text
