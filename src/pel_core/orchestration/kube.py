"""Read-only access to MCP-PEL's K3s (E6, ADR-0028), for the operator views.

Fixed argument lists to the installed ``/usr/local/bin/k3s kubectl`` with one of MCP-PEL's two
narrow credentials, never the cluster's admin one. Only ``get`` of a few kinds, in the mcp-pel
namespace (nodes are cluster-wide), and the API server's public ``/version`` and ``/readyz``.
Anything that fails reads as unavailable: nothing is guessed.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pel_core.system.telemetry import run_fixed

K3S = "/usr/local/bin/k3s"
NAMESPACE = "mcp-pel"
NAMESPACED = frozenset({"pods", "deployments", "jobs", "events"})
CLUSTER = frozenset({"nodes"})

Runner = Callable[[Sequence[str]], str | None]


class Kubectl:
    def __init__(self, kubeconfig: Path, runner: Runner = run_fixed) -> None:
        self.kubeconfig = kubeconfig
        self._run = runner

    def available(self) -> bool:
        return self.kubeconfig.is_file() and Path(K3S).is_file()

    def _argv(self, *args: str) -> list[str]:
        return [K3S, "kubectl", "--kubeconfig", str(self.kubeconfig), "--request-timeout=5s", *args]

    def get(self, kind: str) -> list[dict[str, Any]] | None:
        """Objects of ``kind`` (namespace mcp-pel, or cluster-wide for nodes); None: unavailable."""
        if kind in NAMESPACED:
            argv = self._argv("-n", NAMESPACE, "get", kind, "-o", "json")
        elif kind in CLUSTER:
            argv = self._argv("get", kind, "-o", "json")
        else:
            raise ValueError(f"not readable here: {kind}")
        if not self.available():
            return None
        raw = self._run(argv)
        if raw is None:
            return None
        try:
            items = json.loads(raw).get("items")
        except (ValueError, AttributeError):
            return None
        return (
            [item for item in items if isinstance(item, dict)] if isinstance(items, list) else None
        )

    def version(self) -> str | None:
        if not self.available():
            return None
        raw = self._run(self._argv("get", "--raw", "/version"))
        try:
            return str(json.loads(raw)["gitVersion"]) if raw else None
        except (ValueError, KeyError, TypeError):
            return None

    def ready(self) -> bool:
        if not self.available():
            return False
        raw = self._run(self._argv("get", "--raw", "/readyz"))
        return raw is not None and raw.strip() == "ok"
