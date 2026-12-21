"""E1.1: the system collector reports what it measures, and says so when it cannot (ADR-0020).

Fake /proc, /sys and command output stand in for the Spark; the device run is in
tests/spark/test_e1_telemetry_device.py.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from pel_core.system import Reading, SystemProbe, as_json

GPU_LINE = "NVIDIA GB10, 37, 61, 48.50, 2411, [N/A], [N/A]\n"
APPS = "22654, 176\n90210, 51200\n"
PS = '{"Names":"mcp-pel-postgres","State":"running","Status":"Up 1 hour (healthy)"}\n'


def fake_root(tmp: Path) -> tuple[Path, Path]:
    proc, sys = tmp / "proc", tmp / "sys"
    proc.mkdir(exist_ok=True)
    (proc / "meminfo").write_text(
        "MemTotal:       127600528 kB\nMemFree:        83359512 kB\n"
        "MemAvailable:   121612236 kB\nCached:         37744152 kB\n"
        "SwapTotal:      16777212 kB\nSwapFree:       14422848 kB\n"
    )
    (proc / "loadavg").write_text("2.31 1.25 1.11 1/1759 697722\n")
    (proc / "stat").write_text("cpu  100 0 100 700 100 0 0 0 0 0\n")
    for name, temp in (("thermal_zone0", "59800"), ("thermal_zone1", "55800")):
        zone = sys / "class/thermal" / name
        zone.mkdir(parents=True, exist_ok=True)
        (zone / "type").write_text("acpitz\n")
        (zone / "temp").write_text(temp + "\n")
    nvme = sys / "class/hwmon/hwmon1"
    nvme.mkdir(parents=True, exist_ok=True)
    (nvme / "name").write_text("nvme\n")
    (nvme / "temp1_input").write_text("52850\n")
    wifi = sys / "class/hwmon/hwmon2"
    wifi.mkdir(parents=True, exist_ok=True)
    (wifi / "name").write_text("mt7925_phy0\n")
    (wifi / "temp1_input").write_text("40000\n")
    return proc, sys


def runner_for(outputs: dict[str, str | None]) -> object:
    def run(argv: Sequence[str]) -> str | None:
        for key, value in outputs.items():
            if key in " ".join(argv):
                return value
        return None

    return run


class AdvancingStat:
    """Rewrites /proc/stat between the two samples: 50% busy over the interval."""

    def __init__(self, proc: Path) -> None:
        self.proc = proc

    def __call__(self, seconds: float) -> None:
        (self.proc / "stat").write_text("cpu  150 0 150 750 150 0 0 0 0 0\n")


def probe(tmp_path: Path, **outputs: str | None) -> SystemProbe:
    proc, sys = fake_root(tmp_path)
    defaults = {"query-gpu": GPU_LINE, "query-compute-apps": APPS, "docker": PS}
    return SystemProbe(
        proc=proc, sys=sys, runner=runner_for(defaults | outputs),  # type: ignore[arg-type]
        sleep=AdvancingStat(proc), folders={"artifacts": tmp_path / "artifacts"},
        mount=tmp_path,
    )  # fmt: skip


def test_memory_is_measured_in_mib_from_meminfo(tmp_path: Path) -> None:
    memory = probe(tmp_path).memory()
    assert memory["total"] == Reading(124609, "MiB", str(tmp_path / "proc/meminfo"))
    assert memory["available"].value == 118761
    assert memory["swap_free"].value == 14084


def test_gpu_memory_totals_are_unavailable_not_invented(tmp_path: Path) -> None:
    gpu = probe(tmp_path).gpu()
    assert (gpu["utilization.gpu"].value, gpu["temperature.gpu"].value) == (37.0, 61.0)
    assert gpu["power.draw"].value == 48.5
    for name in ("memory.used", "memory.total"):
        assert gpu[name].available is False
        assert gpu[name].value is None
        assert "shares system memory" in (gpu[name].note or "")


def test_gpu_processes_are_counted_and_summed(tmp_path: Path) -> None:
    processes = probe(tmp_path).gpu_processes()
    assert processes["count"].value == 2
    assert processes["memory"].value == 51376


def test_without_nvidia_smi_every_gpu_reading_says_unavailable(tmp_path: Path) -> None:
    probed = probe(tmp_path, **{"query-gpu": None, "query-compute-apps": None})
    assert all(not r.available for r in probed.gpu().values())
    assert all(not r.available for r in probed.gpu_processes().values())


def test_cpu_utilization_comes_from_two_samples(tmp_path: Path) -> None:
    cpu = probe(tmp_path).cpu()
    assert cpu["utilization"].value == 50.0
    assert cpu["load_1m"].value == 2.31


def test_thermal_reads_zones_and_disks_but_not_unrelated_chips(tmp_path: Path) -> None:
    thermal = probe(tmp_path).thermal()
    assert thermal["thermal_zone0:acpitz"].value == 59.8
    assert thermal["nvme:temp1"].value == 52.85
    assert not any("mt7925" in key for key in thermal)


def test_system_power_is_unavailable_without_a_sensor(tmp_path: Path) -> None:
    probed = probe(tmp_path)
    power = probed.power(probed.gpu())
    assert power["gpu"].value == 48.5
    assert power["system"].available is False


def test_folder_sizes_and_missing_folders(tmp_path: Path) -> None:
    probed = probe(tmp_path)
    assert probed.storage()["artifacts"].available is False  # not created yet
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts" / "a.bin").write_bytes(b"x" * (3 * 2**20))
    storage = probed.storage()
    assert storage["artifacts"].value >= 3  # type: ignore[operator]
    assert storage["filesystem_available"].available


def test_containers_and_their_health(tmp_path: Path) -> None:
    rows = probe(tmp_path).containers()
    assert rows == [{"name": "mcp-pel-postgres", "state": "running", "health": "healthy",
                     "status": "Up 1 hour (healthy)"}]  # fmt: skip
    assert isinstance(probe(tmp_path, docker=None).containers(), Reading)


@pytest.mark.parametrize("broken", ["meminfo", "stat", "loadavg"])
def test_unreadable_sources_are_reported_not_guessed(tmp_path: Path, broken: str) -> None:
    probed = probe(tmp_path)
    (probed.proc / broken).unlink()
    snapshot = as_json(probed.snapshot())
    flat = [r for group in ("memory", "cpu") for r in snapshot[group].values()]
    assert any(r["available"] is False for r in flat)
    assert all(r["value"] is None for r in flat if r["available"] is False)
