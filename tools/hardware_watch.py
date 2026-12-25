"""Record this Spark's hardware state once a second, durably, while heavy GPU work runs.

Written after two freezes during video generation (2026-12-24) left no trace in the system log:
each line is flushed and fsynced, so the last seconds before a freeze survive it.

Records only machine readings: UTC time, GPU temperature, power draw and clock-event reasons
(nvidia-smi), the ACPI thermal zones, MemAvailable, swap, 1-minute load, and which MCP-PEL model
containers are running. Never a prompt, a file or a process's arguments.

Usage (read-only, no sudo):
    uv run python tools/hardware_watch.py [--seconds N] [--out FILE]
Default output: ~/.local/share/mcp-pel/logs/hardware-<UTC date>.log (owner-only).
"""

from __future__ import annotations

import argparse
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

GPU_FIELDS = "temperature.gpu,power.draw,clocks_event_reasons.active,utilization.gpu"


def _meminfo() -> dict[str, int]:
    found: dict[str, int] = {}
    with open("/proc/meminfo", encoding="utf-8") as stream:
        for line in stream:
            key, _, rest = line.partition(":")
            if key in ("MemAvailable", "SwapFree", "SwapTotal", "Cached"):
                found[key] = int(rest.split()[0]) // 1024  # MiB
    return found


def _thermal() -> str:
    temps = []
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*")):
        try:
            temps.append(str(int((zone / "temp").read_text()) // 1000))
        except (OSError, ValueError):
            continue
    return "/".join(temps)


def _gpu() -> str:
    try:
        out = subprocess.run(  # noqa: S603 - fixed argv, read-only query
            ["/usr/bin/nvidia-smi", f"--query-gpu={GPU_FIELDS}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.strip()  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return "gpu=unavailable"
    temp, power, reasons, util = ([*out.split(", "), "", "", "", ""])[:4]
    return f"gpu_c={temp} gpu_w={power} gpu_util={util} clocks={reasons}"


def _containers() -> str:
    try:
        out = subprocess.run(
            ["/usr/bin/docker", "ps", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=5, check=False,
        ).stdout.split()  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return "apps=unavailable"
    apps = [n.removeprefix("mcp-pel-") for n in out
            if n.startswith("mcp-pel-") and n not in ("mcp-pel-postgres", "mcp-pel-keycloak",
                                                         "mcp-pel-qdrant")]  # fmt: skip
    return "apps=" + (",".join(sorted(apps)) or "-")


def line() -> str:
    mem = _meminfo()
    load = os.getloadavg()[0]
    return (
        f"{datetime.now(UTC).isoformat(timespec='seconds')} {_gpu()} acpi_c={_thermal()} "
        f"mem_avail_mib={mem.get('MemAvailable', -1)} cached_mib={mem.get('Cached', -1)} "
        f"swap_free_mib={mem.get('SwapFree', -1)} load1={load:.2f} {_containers()}"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seconds", type=int, default=0, help="stop after N seconds (0: run on)")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    out = args.out or (
        Path.home() / ".local/share/mcp-pel/logs" / f"hardware-{datetime.now(UTC):%Y%m%d}.log"
    )
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    started = time.monotonic()
    descriptor = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        while not args.seconds or time.monotonic() - started < args.seconds:
            os.write(descriptor, (line() + "\n").encode())
            os.fsync(descriptor)  # the last seconds before a freeze must survive it
            time.sleep(max(0.0, 1.0 - (time.monotonic() - started) % 1.0))
    except KeyboardInterrupt:
        pass
    finally:
        os.close(descriptor)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
