"""Measured system state for the operator (E1, ADR-0020).

Reads, never changes: ``nvidia-smi`` (GPU utilization, temperature, power, clock, per-process
GPU memory), ``/proc`` (memory, CPU time, load), ``/sys`` (thermal zones, hwmon sensors), the
filesystem (capacity, and sizes of MCP-PEL's own folders) and Docker (MCP-PEL's containers).

Every value is a :class:`Reading`. It is either measured, with its unit and source, or
``available=False`` with the reason, for example GPU memory totals, which the GB10 does not
report because its GPU shares system memory. Nothing is estimated and shown as measured.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

Runner = Callable[[Sequence[str]], str | None]
"""Runs a fixed command and returns its stdout, or None if it failed or is missing."""

NVIDIA_SMI = "/usr/bin/nvidia-smi"
DOCKER = "/usr/bin/docker"
GPU_FIELDS = ("name", "utilization.gpu", "temperature.gpu", "power.draw", "clocks.sm",
              "memory.used", "memory.total")  # fmt: skip


def run_fixed(argv: Sequence[str], timeout: float = 10.0) -> str | None:
    """Run one fixed command; None if it is missing, fails or times out."""
    try:
        ran = subprocess.run(  # noqa: S603 - fixed argv from this module only
            list(argv), capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return ran.stdout if ran.returncode == 0 else None


@dataclass(frozen=True)
class Reading:
    value: float | int | str | None
    unit: str
    source: str
    available: bool = True
    note: str | None = None

    @classmethod
    def missing(cls, unit: str, source: str, note: str) -> Reading:
        return cls(None, unit, source, available=False, note=note)


def _number(text: str) -> float | None:
    text = text.strip()
    if not text or text.startswith("[") or text.upper() in {"N/A", "NOT SUPPORTED"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


@dataclass
class SystemProbe:
    """Collects one snapshot. Paths and the command runner are injectable for tests."""

    proc: Path = Path("/proc")
    sys: Path = Path("/sys")
    runner: Runner = run_fixed
    sleep: Callable[[float], None] = time.sleep
    folders: Mapping[str, Path] = field(default_factory=dict)
    """Category name -> folder whose size is measured (MCP-PEL's own folders)."""
    mount: Path = Path("/")

    # --- memory: one physical pool shared by CPU and GPU --------------------------------

    def memory(self) -> dict[str, Reading]:
        source = str(self.proc / "meminfo")
        try:
            lines = (self.proc / "meminfo").read_text().splitlines()
        except OSError:
            note = "meminfo unreadable"
            return {k: Reading.missing("MiB", source, note) for k in ("total", "available")}
        values: dict[str, int] = {}
        for line in lines:
            name, _, rest = line.partition(":")
            parts = rest.split()
            if parts and parts[0].isdigit():
                values[name] = int(parts[0]) // 1024  # kB -> MiB
        out: dict[str, Reading] = {}
        for key, name in (("total", "MemTotal"), ("available", "MemAvailable"),
                          ("free", "MemFree"), ("cached", "Cached"),
                          ("swap_total", "SwapTotal"), ("swap_free", "SwapFree")):  # fmt: skip
            out[key] = (
                Reading(values[name], "MiB", source)
                if name in values
                else Reading.missing("MiB", source, f"{name} not reported")
            )
        return out

    # --- GPU ---------------------------------------------------------------------------

    def gpu(self) -> dict[str, Reading]:
        source = "nvidia-smi --query-gpu"
        units = {"utilization.gpu": "%", "temperature.gpu": "C", "power.draw": "W",
                 "clocks.sm": "MHz", "memory.used": "MiB", "memory.total": "MiB"}  # fmt: skip
        raw = self.runner([NVIDIA_SMI, f"--query-gpu={','.join(GPU_FIELDS)}",
                           "--format=csv,noheader,nounits"])  # fmt: skip
        if raw is None or not raw.strip():
            missing = "nvidia-smi unavailable"
            return {f: Reading.missing(units.get(f, ""), source, missing) for f in GPU_FIELDS}
        cells = [c.strip() for c in raw.strip().splitlines()[0].split(",")]
        out: dict[str, Reading] = {"name": Reading(cells[0], "", source)}
        for name, cell in zip(GPU_FIELDS[1:], cells[1:], strict=False):
            number = _number(cell)
            note = (
                "the GB10 GPU shares system memory; see memory" if name.startswith("memory.")
                else "not reported by this GPU"
            )  # fmt: skip
            out[name] = (
                Reading(number, units[name], source)
                if number is not None
                else Reading.missing(units[name], source, note)
            )
        return out

    def gpu_processes(self) -> dict[str, Reading]:
        """How many processes hold GPU memory and how much in total (operator view)."""
        source = "nvidia-smi --query-compute-apps"
        raw = self.runner([NVIDIA_SMI, "--query-compute-apps=pid,used_memory",
                           "--format=csv,noheader,nounits"])  # fmt: skip
        if raw is None:
            return {"count": Reading.missing("", source, "nvidia-smi unavailable"),
                    "memory": Reading.missing("MiB", source, "nvidia-smi unavailable")}  # fmt: skip
        rows = [line.split(",") for line in raw.strip().splitlines() if line.strip()]
        sizes = [_number(r[1]) for r in rows if len(r) > 1]
        known = [s for s in sizes if s is not None]
        return {
            "count": Reading(len(rows), "", source),
            "memory": (
                Reading(int(sum(known)), "MiB", source)
                if len(known) == len(sizes)
                else Reading.missing("MiB", source, "per-process memory not reported")
            ),
        }

    # --- CPU ---------------------------------------------------------------------------

    def _cpu_times(self) -> tuple[int, int] | None:
        try:
            first = (self.proc / "stat").read_text().splitlines()[0].split()
        except (OSError, IndexError):
            return None
        numbers = [int(x) for x in first[1:] if x.isdigit()]
        if len(numbers) < 5:
            return None
        idle = numbers[3] + numbers[4]  # idle + iowait
        return sum(numbers), idle

    def cpu(self, interval: float = 0.25) -> dict[str, Reading]:
        stat, load = str(self.proc / "stat"), str(self.proc / "loadavg")
        before = self._cpu_times()
        self.sleep(interval)
        after = self._cpu_times()
        out: dict[str, Reading] = {"cores": Reading(os.cpu_count() or 0, "", "os.cpu_count")}
        if before is None or after is None or after[0] <= before[0]:
            out["utilization"] = Reading.missing("%", stat, "no CPU time sample")
        else:
            total, idle = after[0] - before[0], after[1] - before[1]
            out["utilization"] = Reading(round(100.0 * (total - idle) / total, 1), "%", stat)
        try:
            one, five, fifteen = (self.proc / "loadavg").read_text().split()[:3]
            out |= {"load_1m": Reading(float(one), "", load),
                    "load_5m": Reading(float(five), "", load),
                    "load_15m": Reading(float(fifteen), "", load)}  # fmt: skip
        except (OSError, ValueError):
            out["load_1m"] = Reading.missing("", load, "loadavg unreadable")
        return out

    # --- thermal and power -------------------------------------------------------------

    def thermal(self) -> dict[str, Reading]:
        out: dict[str, Reading] = {}
        for zone in sorted((self.sys / "class/thermal").glob("thermal_zone*")):
            try:
                kind = (zone / "type").read_text().strip()
                milli = int((zone / "temp").read_text().strip())
            except (OSError, ValueError):
                continue
            out[f"{zone.name}:{kind}"] = Reading(milli / 1000.0, "C", str(zone / "temp"))
        for hwmon in sorted((self.sys / "class/hwmon").glob("hwmon*")):
            try:
                name = (hwmon / "name").read_text().strip()
            except OSError:
                continue
            if name != "nvme":
                continue  # ACPI zones are above; other chips (Wi-Fi) are not system health
            for sensor in sorted(hwmon.glob("temp*_input")):
                try:
                    milli = int(sensor.read_text().strip())
                except (OSError, ValueError):
                    continue
                out[f"nvme:{sensor.name.removesuffix('_input')}"] = Reading(
                    milli / 1000.0, "C", str(sensor)
                )
        if not out:
            out["none"] = Reading.missing("C", str(self.sys / "class"), "no thermal sensors")
        return out

    def power(self, gpu: Mapping[str, Reading]) -> dict[str, Reading]:
        sensors = [p for p in (self.sys / "class/hwmon").glob("hwmon*/power*_input") if p.is_file()]
        system = Reading.missing("W", str(self.sys / "class/hwmon"), "no system power sensor")
        if sensors:
            try:
                micro = sum(int(p.read_text().strip()) for p in sensors)
                system = Reading(round(micro / 1e6, 1), "W", "hwmon power*_input")
            except (OSError, ValueError):
                pass
        return {"gpu": gpu.get("power.draw", Reading.missing("W", "nvidia-smi", "n/a")),
                "system": system}  # fmt: skip

    # --- storage -----------------------------------------------------------------------

    def storage(self) -> dict[str, Reading]:
        out: dict[str, Reading] = {}
        try:
            fs = os.statvfs(self.mount)
            out["filesystem_total"] = Reading(fs.f_blocks * fs.f_frsize // 2**20, "MiB", "statvfs")
            out["filesystem_available"] = Reading(fs.f_bavail * fs.f_frsize // 2**20, "MiB",
                                                  "statvfs")  # fmt: skip
        except OSError:
            out["filesystem_total"] = Reading.missing("MiB", "statvfs", "statvfs failed")
        for category, folder in self.folders.items():
            out[category] = _folder_size(folder)
        return out

    # --- containers --------------------------------------------------------------------

    def containers(self) -> list[dict[str, str]] | Reading:
        raw = self.runner([DOCKER, "ps", "--all", "--filter", "name=^mcp-pel-",
                           "--format", "{{json .}}"])  # fmt: skip
        if raw is None:
            return Reading.missing("", "docker ps", "docker unavailable")
        rows = []
        for line in raw.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            status = str(item.get("Status", ""))
            health = (
                "healthy" if "(healthy)" in status
                else "unhealthy" if "(unhealthy)" in status else "none"
            )  # fmt: skip
            rows.append({"name": str(item.get("Names", "")), "state": str(item.get("State", "")),
                         "health": health, "status": status[:60]})  # fmt: skip
        return rows

    # --- everything --------------------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        gpu = self.gpu()
        return {
            "measured_at": datetime.now(UTC).isoformat(),
            "memory": self.memory(),
            "gpu": gpu,
            "gpu_processes": self.gpu_processes(),
            "cpu": self.cpu(),
            "thermal": self.thermal(),
            "power": self.power(gpu),
            "storage": self.storage(),
            "containers": self.containers(),
        }


def _folder_size(folder: Path) -> Reading:
    """Bytes allocated under one folder (MiB), without following links; unreadable entries are
    skipped and said so."""
    source = f"walk {folder}"
    if not folder.exists():
        return Reading.missing("MiB", source, "folder does not exist")
    total, skipped = 0, 0
    for root, dirs, files in os.walk(folder, onerror=lambda _: None, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_blocks * 512
            except OSError:
                skipped += 1
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
    note = f"{skipped} entries unreadable" if skipped else None
    return Reading(total // 2**20, "MiB", source, note=note)


def as_json(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """The snapshot with every Reading as a plain dictionary (for the console API)."""

    def convert(value: Any) -> Any:
        if isinstance(value, Reading):
            return asdict(value)
        if isinstance(value, Mapping):
            return {k: convert(v) for k, v in value.items()}
        if isinstance(value, list):
            return [convert(v) for v in value]
        return value

    return {k: convert(v) for k, v in snapshot.items()}
