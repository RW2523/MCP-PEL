"""What the operator sees of orchestration (E6, ADR-0028): actions 81-83, 85, 86, 89, 90.

Console only, read only. Everything is measured or marked unavailable:

- Docker: MCP-PEL's own containers only (names ``mcp-pel-*``), never EchoMind's or anyone else's.
- K3s: the mcp-pel namespace through the console's read-only identity (``mcp-pel-observer``).
- Workers: ``pel.worker_status``, as the gateway publishes it.

No environment variables, arguments, logs or mounts are ever shown, since those could hold
secrets or private data: only names, states, counts, images and resource figures.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Engine, text

from pel_core.budgets import BUDGETS
from pel_core.clock import Clock
from pel_core.orchestration import PROFILES, Mode, placement
from pel_core.orchestration.kube import Kubectl
from pel_core.system.telemetry import DOCKER, run_fixed

CONTAINER = re.compile(r"^mcp-pel-[a-z0-9][a-z0-9-]{0,47}$")
POD = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
WORKER = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
STALE = timedelta(seconds=30)
UNAVAILABLE = {"available": False}

Runner = Callable[[Sequence[str]], str | None]


def unavailable(why: str) -> dict[str, Any]:
    return {"available": False, "note": why}


@dataclass
class OrchestratorView:
    mode: Mode
    engine: Engine
    clock: Clock
    kube: Kubectl | None
    node_snapshot: Callable[[], Mapping[str, Any]]
    """The console's measured system snapshot (E1), for the standalone node."""
    runner: Runner = run_fixed

    # --- 81 ---------------------------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        docker = self.runner([DOCKER, "version", "--format", "{{.Server.Version}}"])
        out: dict[str, Any] = {
            "mode": self.mode,
            "docker": {"available": docker is not None,
                       **({"version": docker.strip()} if docker else {})},
            "apps": {app: placement(app, self.mode) for app in PROFILES},
        }  # fmt: skip
        if self.mode == "k3s":
            if self.kube is None or not self.kube.available():
                out["k3s"] = unavailable("not installed (deploy/k3s/install.sh)")
            else:
                version = self.kube.version()
                out["k3s"] = (
                    {"available": True, "version": version, "ready": self.kube.ready()}
                    if version else unavailable("not running (sudo systemctl start k3s)")
                )  # fmt: skip
        return out

    # --- 82 ---------------------------------------------------------------------------------------

    def nodes(self) -> dict[str, Any]:
        if self.mode == "k3s":
            items = self.kube.get("nodes") if self.kube else None
            if items is None:
                return {"nodes": [], **unavailable("K3s not reachable")}
            return {"nodes": [_node(item) for item in items]}
        snap = self.node_snapshot()
        memory = snap.get("memory", {}).get("total")
        gpu = snap.get("gpu", {}).get("name")
        docker = self.runner([DOCKER, "version", "--format", "{{.Server.Version}}"])
        return {"nodes": [{
            "name": "this-spark", "kind": "standalone",
            # Measured: the node can run MCP-PEL's containers when its Docker answers.
            "ready": docker is not None,
            "memory_total": _reading(memory), "gpu": _reading(gpu),
        }]}  # fmt: skip

    # --- 83 / 90: workers -------------------------------------------------------------------------

    def _worker_rows(self) -> list[dict[str, Any]]:
        now = self.clock()
        with self.engine.connect() as db:
            rows = db.execute(text(
                "SELECT name, pool, state, jobs_done, jobs_failed, restarts, busy_seconds, "
                "started_at, last_seen FROM pel.worker_status ORDER BY pool NULLS FIRST, name"
            )).all()  # fmt: skip
        out = []
        for r in rows:
            reporting = now - r.last_seen <= STALE and r.state != "stopped"
            uptime = max((r.last_seen - r.started_at).total_seconds(), 0.0)
            out.append({
                "name": r.name, "pool": r.pool,
                "state": r.state if reporting else "not_reporting",
                "last_seen": _iso(r.last_seen), "started_at": _iso(r.started_at),
                "jobs_done": r.jobs_done, "jobs_failed": r.jobs_failed, "restarts": r.restarts,
                "busy_seconds": round(r.busy_seconds, 1),
                "utilization": round(r.busy_seconds / uptime, 3) if uptime >= 1 else None,
            })  # fmt: skip
        return out

    def workers(self) -> dict[str, Any]:
        return {"workers": self._worker_rows()}

    def worker(self, name: str) -> dict[str, Any] | None:
        if not WORKER.fullmatch(name):
            return None
        return next((w for w in self._worker_rows() if w["name"] == name), None)

    def metrics(self) -> dict[str, Any]:
        """Per worker (measured by the gateway), per pool (from the job table, last hour) and per
        container (``docker stats``; K3s pods: unavailable, its metrics server is off)."""
        since = self.clock() - timedelta(hours=1)
        with self.engine.connect() as db:
            pools = db.execute(text(
                "SELECT pool, "
                "count(*) FILTER (WHERE state IN ('queued', 'retry_wait')) AS queued, "
                "count(*) FILTER (WHERE state IN ('running', 'cancel_requested')) AS running, "
                "count(*) FILTER (WHERE state = 'succeeded' AND updated_at > :since) AS succeeded, "
                "count(*) FILTER (WHERE state IN ('failed', 'timed_out') AND updated_at > :since) "
                "AS failed FROM pel.jobs GROUP BY pool ORDER BY pool"
            ), {"since": since}).all()  # fmt: skip
        out: dict[str, Any] = {
            "workers": self._worker_rows(),
            "pools": [{"pool": p.pool, "queued": p.queued, "running": p.running,
                       "succeeded_last_hour": p.succeeded, "failed_last_hour": p.failed}
                      for p in pools],
            "containers": self._docker_stats(),
            # What is limited and how hard (final stabilization): hard, admission, scheduling or
            # estimate, never presented as stronger than it is.
            "budgets": [{"resource": b.resource, "kind": b.kind, "mechanism": b.mechanism,
                         "scope": b.scope} for b in BUDGETS],
        }  # fmt: skip
        if self.mode == "k3s":
            out["pods"] = unavailable("the K3s metrics server is off (deploy/k3s/config.yaml)")
        return out

    def _docker_stats(self) -> list[dict[str, Any]] | dict[str, Any]:
        raw = self.runner([DOCKER, "stats", "--no-stream", "--format", "{{json .}}"])
        if raw is None:
            return unavailable("docker unavailable")
        rows = []
        for line in raw.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            name = str(item.get("Name", ""))
            if CONTAINER.fullmatch(name):
                rows.append({"name": name, "cpu": str(item.get("CPUPerc", ""))[:16],
                             "memory": str(item.get("MemUsage", ""))[:40],
                             "pids": str(item.get("PIDs", ""))[:8]})  # fmt: skip
        return rows

    # --- 85 / 86: containers ----------------------------------------------------------------------

    def containers(self) -> dict[str, Any]:
        out: dict[str, Any] = {"docker": self._docker_list()}
        if self.mode == "k3s":
            pods = self.kube.get("pods") if self.kube else None
            out["k3s"] = (
                [_pod(item) for item in pods] if pods is not None
                else unavailable("K3s not reachable")
            )  # fmt: skip
        return out

    def _docker_list(self) -> list[dict[str, Any]] | dict[str, Any]:
        raw = self.runner([DOCKER, "ps", "--all", "--filter", "name=^mcp-pel-",
                           "--format", "{{json .}}"])  # fmt: skip
        if raw is None:
            return unavailable("docker unavailable")
        rows = []
        for line in raw.splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue
            name = str(item.get("Names", ""))
            if CONTAINER.fullmatch(name):
                rows.append({"name": name, "runtime": "docker", "state": str(item.get("State", "")),
                             "status": str(item.get("Status", ""))[:60]})  # fmt: skip
        return rows

    def container(self, name: str) -> dict[str, Any] | None:
        if CONTAINER.fullmatch(name):
            raw = self.runner([DOCKER, "inspect", "--type", "container", name])
            try:
                item = json.loads(raw)[0] if raw else None
            except (ValueError, IndexError):
                item = None
            if not isinstance(item, dict):
                return None
            state = item.get("State") or {}
            host = item.get("HostConfig") or {}
            return {
                "name": name, "runtime": "docker", "state": state.get("Status"),
                "health": (state.get("Health") or {}).get("Status", "none"),
                "started_at": state.get("StartedAt"), "restart_count": item.get("RestartCount"),
                "image": str(item.get("Config", {}).get("Image", ""))[:200],
                "read_only_root": host.get("ReadonlyRootfs"),
                "memory_limit_bytes": host.get("Memory"), "pids_limit": host.get("PidsLimit"),
                "capabilities_dropped": host.get("CapDrop"),
                "network": host.get("NetworkMode"),
                "ports": {str(k): [f"{b.get('HostIp')}:{b.get('HostPort')}" for b in (v or [])]
                          for k, v in (item.get("NetworkSettings", {}).get("Ports") or {}).items()},
            }  # fmt: skip
        if self.mode == "k3s" and POD.fullmatch(name) and self.kube is not None:
            pods = self.kube.get("pods") or []
            found = next((p for p in pods if p.get("metadata", {}).get("name") == name), None)
            return _pod(found, detail=True) if found else None
        return None

    # --- 89: workloads ----------------------------------------------------------------------------

    def workloads(self) -> dict[str, Any]:
        with self.engine.connect() as db:
            apps = {r.app_id: r for r in db.execute(text(
                "SELECT app_id, state, failures FROM pel.app_instances"
            )).all()}  # fmt: skip
        deployments: dict[str, dict[str, Any]] = {}
        if self.mode == "k3s" and self.kube is not None:
            for item in self.kube.get("deployments") or []:
                app = item.get("metadata", {}).get("labels", {}).get("org.mcp-pel/app")
                if isinstance(app, str):
                    status = item.get("status") or {}
                    deployments[app] = {"replicas": status.get("replicas", 0),
                                        "ready": status.get("readyReplicas", 0)}  # fmt: skip
        out = []
        for app in PROFILES:
            row = apps.get(app)
            entry: dict[str, Any] = {
                "app_id": app,
                "runs_in": placement(app, self.mode),
                "lifecycle_state": row.state if row else "never_started",
                "failures": row.failures if row else 0,
            }
            if entry["runs_in"] == "k3s":
                entry["deployment"] = deployments.get(app, {"replicas": 0, "ready": 0})
            out.append(entry)
        return {"workloads": out}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _reading(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: value.get(k) for k in ("value", "unit", "available", "note") if k in value}
    if hasattr(value, "value"):
        return {"value": value.value, "unit": value.unit, "available": value.available}
    return UNAVAILABLE


def _node(item: Mapping[str, Any]) -> dict[str, Any]:
    status = item.get("status") or {}
    conditions = {c.get("type"): c.get("status") for c in status.get("conditions") or []}
    info = status.get("nodeInfo") or {}
    allocatable = status.get("allocatable") or {}
    return {
        "name": item.get("metadata", {}).get("name"), "kind": "k3s",
        "ready": conditions.get("Ready") == "True",
        "pressure": [k for k in ("MemoryPressure", "DiskPressure", "PIDPressure")
                     if conditions.get(k) == "True"],
        "kubelet": info.get("kubeletVersion"), "runtime": info.get("containerRuntimeVersion"),
        "allocatable": {k: allocatable.get(k) for k in ("cpu", "memory", "pods", "nvidia.com/gpu")},
    }  # fmt: skip


def _pod(item: Mapping[str, Any], detail: bool = False) -> dict[str, Any]:
    meta = item.get("metadata") or {}
    status = item.get("status") or {}
    containers = status.get("containerStatuses") or []
    out: dict[str, Any] = {
        "name": meta.get("name"), "runtime": "k3s", "phase": status.get("phase"),
        "app": (meta.get("labels") or {}).get("org.mcp-pel/app"),
        "ready": all(c.get("ready") for c in containers) if containers else False,
        "restarts": sum(int(c.get("restartCount", 0)) for c in containers),
    }  # fmt: skip
    if detail:
        spec = item.get("spec") or {}
        out |= {
            "started_at": status.get("startTime"), "runtime_class": spec.get("runtimeClassName"),
            "images": [{"image": c.get("image"), "image_id": c.get("imageID")} for c in containers],
            "resources": [{"name": c.get("name"), **(c.get("resources") or {})}
                          for c in spec.get("containers") or []],
            "host_ports": [f"{p.get('hostIP')}:{p.get('hostPort')}"
                           for c in spec.get("containers") or [] for p in c.get("ports") or []
                           if p.get("hostPort")],
        }  # fmt: skip
    return out
