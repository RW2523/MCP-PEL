"""The P3 mock adapter: proves the contracts and the lifecycle without any real application.

It starts nothing and touches no data, network or GPU. Its knobs simulate slow starts, failing
starts and health loss so the lifecycle manager's behaviour can be tested.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from pel_core.adapters.base import AdapterRefused
from pel_core.adapters.contracts import (
    AdapterManifest,
    CompatibilityReport,
    HealthStatus,
    RunResult,
)
from pel_core.adapters.manifests import load_manifest
from pel_core.jobs.grants import SignedGrant

MANIFEST = Path(__file__).resolve().parents[3] / "adapters" / "manifests" / "mock-app.toml"


class MockAdapter:
    def __init__(
        self,
        *,
        start_seconds: float = 0.0,
        fail_starts: int = 0,
        compatible: bool = True,
        manifest: AdapterManifest | None = None,
    ) -> None:
        self._manifest = manifest or load_manifest(MANIFEST)
        self._start_seconds = start_seconds
        self._fail_starts = fail_starts
        self._compatible = compatible
        self._lock = threading.Lock()
        self.running = False
        self.healthy = True
        self.start_calls = 0
        self.stop_calls = 0

    def manifest(self) -> AdapterManifest:
        return self._manifest

    def check_compatibility(self) -> CompatibilityReport:
        if self._compatible:
            return CompatibilityReport(compatible=True)
        return CompatibilityReport(compatible=False, reasons=("simulated_incompatibility",))

    def start(self) -> None:
        with self._lock:
            self.start_calls += 1
            fail = self.start_calls <= self._fail_starts
        time.sleep(self._start_seconds)
        with self._lock:
            self.running = not fail
            self.healthy = not fail

    def health(self) -> HealthStatus:
        with self._lock:
            ok = self.running and self.healthy
        return HealthStatus(healthy=ok, detail="ok" if ok else "not_running")

    def stop(self) -> None:
        with self._lock:
            self.stop_calls += 1
            self.running = False

    def execute(
        self,
        operation: str,
        parameters: Mapping[str, Any],
        grant: SignedGrant | None,
        *,
        should_cancel: Callable[[], bool] = lambda: False,
    ) -> RunResult:
        if grant is None:
            raise AdapterRefused("no_grant")
        if not self.running:
            raise AdapterRefused("not_running")
        if operation not in {b.operation for b in self._manifest.capabilities}:
            raise AdapterRefused("unknown_operation")
        return RunResult(output={"value": int(parameters.get("value", 0))})
