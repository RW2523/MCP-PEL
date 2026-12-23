"""Workload budgets: what is limited, how, and how hard (final stabilization, ADR-0029).

Every budget names its kind of enforcement, so nothing is presented as stronger than it is:

- **hard**: the kernel or the container runtime enforces it; going over kills or refuses.
- **admission**: MCP-PEL refuses or queues new work before it starts, from a measurement.
- **scheduling**: MCP-PEL decides when work runs (caps on concurrency and priorities).
- **estimate**: a figure used for planning, not a limit.

``BUDGETS`` is the reviewed table (the console shows it with live values); ``DiskGuard`` is the
one admission check added here: below a floor of free space on MCP-PEL's data disk, new jobs
and new artifacts are refused rather than filling the disk.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Kind = Literal["hard", "admission", "scheduling", "estimate"]


@dataclass(frozen=True)
class Budget:
    resource: str
    kind: Kind
    mechanism: str
    scope: str


BUDGETS: tuple[Budget, ...] = (
    Budget("memory", "hard", "cgroup MemoryMax (systemd scope), swap off", "each adapter step"),
    Budget("memory", "hard", "container --memory / Kubernetes limits.memory", "each model server"),
    Budget("memory", "hard", "RLIMIT_AS", "each sandboxed computation and adapter step"),
    Budget(
        "memory",
        "admission",
        "unified-memory reservations in the resource ledger, against measured MemAvailable",
        "each application and job",
    ),
    Budget("cpu", "hard", "cgroup CPUQuota (systemd scope)", "each adapter step"),
    Budget("cpu", "hard", "container --cpus / Kubernetes limits.cpu", "each model server"),
    Budget("cpu", "hard", "RLIMIT_CPU", "each sandboxed computation and adapter step"),
    Budget(
        "gpu",
        "admission",
        "unified-memory reservation before a model starts (the GB10 has "
        "no MIG or memory partitioning)",
        "each model application",
    ),
    Budget(
        "gpu",
        "scheduling",
        "GPU pools run one job at a time (pool file); K3s time-slices the GPU into 4 shares",
        "llm, vision, embeddings pools",
    ),
    Budget(
        "processes",
        "hard",
        "cgroup TasksMax / --pids-limit / kubelet pod-max-pids",
        "each step, container and pod",
    ),
    Budget("disk", "hard", "per-user and total artifact quotas", "private artifacts"),
    Budget("disk", "hard", "tmpfs size / emptyDir sizeLimit", "model servers' scratch space"),
    Budget("disk", "hard", "RLIMIT_FSIZE (64 MiB a file)", "each sandboxed computation and step"),
    Budget(
        "disk",
        "admission",
        "free space on the data disk above a floor (DiskGuard)",
        "every new job and artifact",
    ),
    Budget("time", "hard", "wall-clock kill of the process group", "each step and computation"),
    Budget("time", "scheduling", "job timeouts and leases (reconcile)", "each job attempt"),
    Budget(
        "concurrency",
        "scheduling",
        "pool workers and max_running; per-user and per-tenant "
        "unfinished-job limits; pool backpressure (max_queued)",
        "every job",
    ),
    Budget(
        "network",
        "hard",
        "Landlock: TCP connect to one model port only; seccomp: TCP stream sockets only",
        "each adapter step",
    ),
    Budget("network", "hard", "Landlock and seccomp: no network at all", "sandboxed computation"),
    Budget(
        "network",
        "hard",
        "no-NAT Docker network, dead resolver; K3s default-deny network policy and host guard",
        "model servers and pods",
    ),
    Budget(
        "network",
        "admission",
        "egress allowlist, effect permit and approvals",
        "the egress gateway (the only outbound path)",
    ),
    Budget(
        "run time",
        "estimate",
        "7-day run-time history (estimate_job_resources)",
        "advice to callers",
    ),
)


@dataclass
class DiskGuard:
    """Admission check on free space where MCP-PEL keeps its data. Measured at each call."""

    path: Path
    min_free_mib: int
    usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage

    def free_mib(self) -> int | None:
        try:
            return int(self.usage(self.path)[2]) // 2**20
        except OSError:
            return None

    def ok(self) -> bool:
        """Fails closed: an unreadable disk counts as full."""
        free = self.free_mib()
        return free is not None and free >= self.min_free_mib
