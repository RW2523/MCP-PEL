"""Read-only hardware and software inventory for a DGX Spark.

Runs a fixed list of query commands with explicit arguments and no shell.
It installs nothing, starts nothing and changes nothing. The report leaves out
serial numbers, hostnames and IP addresses on purpose.
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ListenerScope = Literal["loopback", "all_interfaces", "specific_interface"]

READ_ONLY_COMMANDS: tuple[tuple[str, ...], ...] = (
    (
        "nvidia-smi",
        "--query-gpu=name,driver_version,memory.total",
        "--format=csv,noheader",
    ),
    ("docker", "version", "--format", "{{.Client.Version}} / {{.Server.Version}}"),
    ("docker", "compose", "version", "--short"),
    ("docker", "ps", "--quiet"),
    ("nvidia-ctk", "--version"),
    ("uv", "--version"),
    ("ss", "-ltnH"),
)
"""The complete set of external commands this module may run."""

_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class Listener:
    port: int
    scope: ListenerScope


def parse_meminfo(text: str) -> dict[str, int]:
    """Parse ``/proc/meminfo`` into bytes per key. Lines that do not parse are skipped."""
    values: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        parts = rest.split()
        if not parts or not parts[0].isdigit():
            continue
        multiplier = 1024 if len(parts) > 1 and parts[1] == "kB" else 1
        values[key.strip()] = int(parts[0]) * multiplier
    return values


def classify_listener(local_address: str) -> Listener | None:
    """Turn one ``ss`` local-address column into a port and how widely it is reachable."""
    host, _, port_text = local_address.rpartition(":")
    if not port_text.isdigit():
        return None
    host = host.split("%", 1)[0].strip("[]")
    scope: ListenerScope
    if host in {"0.0.0.0", "*", "::"}:  # noqa: S104 - classifying, not binding
        scope = "all_interfaces"
    elif host.startswith("127.") or host == "::1":
        scope = "loopback"
    else:
        scope = "specific_interface"
    return Listener(port=int(port_text), scope=scope)


def summarize_listeners(ss_output: str) -> list[Listener]:
    """Unique listening ports from ``ss -ltnH`` output, without any addresses."""
    found: set[Listener] = set()
    for line in ss_output.splitlines():
        columns = line.split()
        if len(columns) < 4:
            continue
        listener = classify_listener(columns[3])
        if listener is not None:
            found.add(listener)
    return sorted(found, key=lambda item: (item.scope, item.port))


def _run(argv: tuple[str, ...]) -> str | None:
    """Run one allowlisted query. Returns None if it is missing, fails or times out."""
    if argv not in READ_ONLY_COMMANDS:
        raise ValueError("command is not in the read-only allowlist")
    executable = shutil.which(argv[0])
    if executable is None:
        return None
    try:
        completed = subprocess.run(  # noqa: S603 - fixed allowlisted argv, no shell
            (executable, *argv[1:]),
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None


def _os_name() -> str:
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip('"')
    except OSError:
        pass
    return platform.system()


def _gib(value: int) -> str:
    return f"{value / 1024**3:.1f} GiB"


def build_report() -> list[str]:
    lines = ["MCP-PEL preflight (read-only)", ""]
    lines.append(f"architecture        {platform.machine()}")
    lines.append(f"operating system    {_os_name()}")
    lines.append(f"kernel              {platform.release()}")
    lines.append(f"cpu cores           {os.cpu_count()}")
    lines.append(f"python              {platform.python_version()}")

    warnings: list[str] = []
    try:
        meminfo = parse_meminfo(Path("/proc/meminfo").read_text(encoding="utf-8"))
    except OSError:
        meminfo = {}
    if "MemTotal" in meminfo and "MemAvailable" in meminfo:
        lines.append(f"memory total        {_gib(meminfo['MemTotal'])}")
        lines.append(f"memory available    {_gib(meminfo['MemAvailable'])}")
    else:
        warnings.append("could not read system memory")

    disk = shutil.disk_usage("/")
    lines.append(f"disk free on /      {_gib(disk.free)} of {_gib(disk.total)}")

    labelled_queries = (
        ("gpu", READ_ONLY_COMMANDS[0]),
        ("docker", READ_ONLY_COMMANDS[1]),
        ("docker compose", READ_ONLY_COMMANDS[2]),
        ("container toolkit", READ_ONLY_COMMANDS[4]),
        ("uv", READ_ONLY_COMMANDS[5]),
    )
    for label, argv in labelled_queries:
        output = _run(argv)
        first_line = output.splitlines()[0] if output else "not available"
        lines.append(f"{label:<20}{first_line}")
        if label == "gpu" and output and "N/A" in output:
            warnings.append(
                "nvidia-smi does not report GPU memory on this unified-memory system; "
                "budget from OS available memory and measured peaks"
            )

    containers = _run(("docker", "ps", "--quiet"))
    if containers is not None:
        count = len(containers.split())
        lines.append(f"running containers  {count}")
        if count:
            warnings.append(f"{count} container(s) already running; do not displace them")

    listeners = summarize_listeners(_run(("ss", "-ltnH")) or "")
    exposed = [str(item.port) for item in listeners if item.scope == "all_interfaces"]
    lines.append(f"ports on all interfaces  {', '.join(exposed) if exposed else 'none'}")
    if exposed:
        warnings.append("services listening on all interfaces: review before exposing a gateway")

    if platform.machine() != "aarch64":
        warnings.append("not aarch64: this is not the DGX Spark reference platform")

    lines.append("")
    lines.append("warnings")
    lines.extend(f"  - {text}" for text in warnings)
    if not warnings:
        lines.append("  none")
    return lines


def main() -> int:
    print("\n".join(build_report()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
