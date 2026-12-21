"""E1.1 on this DGX Spark: real readings, plausible ranges, unavailable where the GB10 has none.

Read-only; starts nothing. Opt-in: ``make spark-smoke``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pel_core.system import SystemProbe

pytestmark = pytest.mark.spark


def test_the_gb10_snapshot_is_measured_and_honest() -> None:
    home = Path.home()
    snapshot = SystemProbe(folders={"models": home / ".local/share/mcp-pel/models"}).snapshot()
    memory, gpu = snapshot["memory"], snapshot["gpu"]
    assert 100_000 < memory["total"].value < 140_000  # MiB: one 128 GB unified pool
    assert 0 < memory["available"].value <= memory["total"].value
    assert "GB10" in str(gpu["name"].value)
    assert 15 <= gpu["temperature.gpu"].value <= 100
    assert 0 < gpu["power.draw"].value < 300
    assert 0 <= gpu["utilization.gpu"].value <= 100
    assert gpu["memory.total"].available is False  # unified memory: not a separate GPU pool
    assert snapshot["power"]["system"].available is False  # no system power sensor here
    zones = [r for k, r in snapshot["thermal"].items() if k.startswith("thermal_zone")]
    assert zones
    assert all(15 <= r.value <= 105 for r in zones)
    assert snapshot["storage"]["models"].value > 10_000  # the planner's weights alone
    names = {c["name"]: c for c in snapshot["containers"]}
    assert names["mcp-pel-postgres"]["state"] == "running"
