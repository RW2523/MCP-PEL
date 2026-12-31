"""Resource-aware planning inputs (E7, ADR-0026): measured, coarse, and advisory only.

A ``Forecast`` answers "can this run now, and roughly how long will it take?" from what MCP-PEL
measures:
- the application's lifecycle outlook (ready, cold, or unavailable: failed, backing off,
  incompatible, or no memory to start it even after evicting idle applications);
- the worker pool's load (idle, busy, full) against the reviewed pool file;
- the median and 90th-percentile run time, and the median queue wait, of the last 7 days'
  successful jobs of that kind, without automated tests' (at least ``MIN_SAMPLES``, else none);
- the GPU's temperature, when ``nvidia-smi`` reports it (else unavailable, never invented).

It never sees a request, a result, a person or a tenant: only counts, durations and states,
rounded before they leave. It only recommends. Admission (pool caps, memory reservations,
per-person limits) and policy still decide every job, and a workflow node that the forecast
expects to fail runs its reviewed fallback instead of waiting.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import Engine, text

from pel_core.adapters.lifecycle import LifecycleManager
from pel_core.clock import Clock
from pel_core.jobs.ask import PLANNER_APP
from pel_core.jobs.images import IMAGE_APP
from pel_core.jobs.inference import TEXT_APP
from pel_core.jobs.pools import PoolConfig

CAPABILITY_APPS: dict[str, str | None] = {
    "generate_structured_output": TEXT_APP,  # ADR-0047
    "generate_text": TEXT_APP, "analyze_image": TEXT_APP, "index_document": TEXT_APP,
    "search_documents": TEXT_APP, "answer_from_documents": TEXT_APP, "vision_session": TEXT_APP,
    "build_knowledge_graph": TEXT_APP, "answer_from_graph": TEXT_APP,  # W3 (ADR-0037)
    "summarize_documents": TEXT_APP, "compare_documents": TEXT_APP,  # ADR-0056
    "generate_video": IMAGE_APP, "generate_video_from_image": IMAGE_APP,  # W3 (ADR-0038)
    "ask": PLANNER_APP, "run_agent": PLANNER_APP, "generate_image": IMAGE_APP,
    "run_workflow": None, "mock_long_task": None, "apply_code_change": None,
    "execute_browser_task": None,
    "transcribe_audio": None, "generate_audio": None, "voice_session": None,  # confined steps
    "analyze_video": TEXT_APP, "process_video": None, "invoke_private_api": None,  # ADR-0051
    "generate_embeddings": TEXT_APP,
    "analyze_document": None,  # a confined reader; only scans need the vision model
    # F2 (ADR-0034): the backend is the caller's argument; the outlook shows the default one.
    "benchmark_model": TEXT_APP, "evaluate_model": TEXT_APP,
}  # fmt: skip
"""Which application a job of each kind needs (None: no model application)."""
TOOL_JOBS = {"submit_mock_task": "mock_long_task", "start_vision_session": "vision_session",
             "start_voice_session": "voice_session"}  # fmt: skip
"""Public tool names whose job capability differs."""
MIN_SAMPLES = 5
HISTORY_DAYS = 7
CACHE_SECONDS = 60.0
HOT_GPU_CELSIUS = 85.0

TEST_CLIENTS = frozenset(
    {"pel-test-runner", "pel-test-runner-b", "pel-app-test", "pel-console-test",
     "pel-viewer-test", "pel-workspace-test"}
)  # fmt: skip
"""Clients only automated tests use. Their jobs mostly meet a scripted model that answers at once,
so they would make every typical time far too short (found in the Mac check, 2026-12-30)."""

_HISTORY = text(
    """
    WITH runs AS (
        SELECT j.created_at,
               min(e.at) FILTER (WHERE e.to_state = 'running') AS started,
               max(e.at) FILTER (WHERE e.to_state = 'succeeded') AS done
        FROM pel.jobs j JOIN pel.job_events e ON e.job_id = j.id
        WHERE j.capability = :capability AND j.state = 'succeeded' AND j.updated_at > :since
          AND (j.client_id IS NULL OR j.client_id <> ALL(:ignored))
        GROUP BY j.id, j.created_at
    )
    SELECT count(*) AS n,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM done - started)) AS p50,
           percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM done - started)) AS p90,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM started - created_at))
               AS wait
    FROM runs WHERE started IS NOT NULL AND done IS NOT NULL AND done >= started
    """
)
_LOAD = text(
    "SELECT count(*) FILTER (WHERE state IN ('queued', 'retry_wait')) AS queued, "
    "count(*) FILTER (WHERE state IN ('running', 'cancel_requested')) AS running "
    "FROM pel.jobs WHERE pool = :pool"
)


@dataclass(frozen=True)
class History:
    samples: int
    run_p50: float
    run_p90: float
    wait_p50: float


def rounded_seconds(value: float) -> int:
    """Two significant figures at most, so durations leak as little as possible."""
    if value < 10:
        return max(1, round(value))
    digits = len(str(int(value))) - 2
    return int(round(value, -digits))


def wait_bucket(load: str | None, history: History | None) -> str:
    if load == "full":
        return "refused_until_room"
    if load == "idle":
        return "none"
    if history is None:
        return "unknown"
    wait = history.wait_p50
    return "under_1_min" if wait < 60 else "1_to_5_min" if wait < 300 else "over_5_min"


class Forecast:
    def __init__(
        self,
        engine: Engine,
        clock: Clock,
        *,
        lifecycle: LifecycleManager | None = None,
        pools: PoolConfig | None = None,
        gpu_temperature: Callable[[], float | None] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        ignore_clients: frozenset[str] = TEST_CLIENTS,
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._lifecycle = lifecycle
        self._pools = pools
        self._gpu_temperature = gpu_temperature
        self._monotonic = monotonic
        self._ignored = sorted(ignore_clients)
        self._cache: dict[str, tuple[float, History | None]] = {}
        self._lock = threading.Lock()

    # --- the parts ------------------------------------------------------------------------

    def app_outlook(self, capability: str) -> tuple[str, str]:
        """(``none`` | ``ready`` | ``cold`` | ``unavailable``, reason)."""
        app = CAPABILITY_APPS.get(capability)
        if app is None:
            return "none", "no_model_application"
        if self._lifecycle is None or not self._lifecycle.has(app):
            return "unavailable", "not_installed"
        return self._lifecycle.outlook(app)

    def feasible_now(self, capability: str) -> bool:
        """For workflows: False only when the application cannot start now (E7)."""
        return self.app_outlook(capability)[0] != "unavailable"

    def history(self, capability: str) -> History | None:
        now = self._monotonic()
        with self._lock:
            cached = self._cache.get(capability)
            if cached is not None and now - cached[0] < CACHE_SECONDS:
                return cached[1]
        with self._engine.connect() as db:
            row = db.execute(
                _HISTORY,
                {
                    "capability": capability,
                    "since": self._clock() - timedelta(days=HISTORY_DAYS),
                    "ignored": self._ignored,
                },
            ).one()
        found = (
            History(int(row.n), float(row.p50), float(row.p90), float(row.wait))
            if row.n >= MIN_SAMPLES and row.p50 is not None
            else None
        )
        with self._lock:
            self._cache[capability] = (now, found)
        return found

    def pool_load(self, capability: str) -> str | None:
        if self._pools is None or capability not in self._pools.capabilities:
            return None
        pool = self._pools.pool_for(capability)
        spec = self._pools.pools.get(pool)  # type: ignore[call-overload]
        if spec is None:
            return None
        with self._engine.connect() as db:
            row = db.execute(_LOAD, {"pool": pool}).one()
        if row.queued + row.running >= spec.max_queued:
            return "full"  # the same rule as admission: every unfinished job in the pool counts
        if row.running < spec.max_running and row.queued == 0:
            return "idle"
        return "busy"

    def gpu_hot(self) -> bool | None:
        if self._gpu_temperature is None:
            return None
        celsius = self._gpu_temperature()
        return None if celsius is None else celsius >= HOT_GPU_CELSIUS

    # --- the answer -----------------------------------------------------------------------

    def estimate(self, capability: str) -> dict[str, Any]:
        app, reason = self.app_outlook(capability)
        load = self.pool_load(capability)
        history = self.history(capability)
        hot = self.gpu_hot()
        if app == "unavailable":
            advice = "unavailable"
        elif load == "full":
            advice = "try_later"
        elif app == "cold":
            advice = "expect_cold_start"
        elif load == "busy" or hot:
            advice = "expect_wait"
        else:
            advice = "run_now"
        return {
            "capability": capability,
            "advice": advice,
            "application": app,
            "application_reason": reason,
            "pool_load": load,
            "expected_wait": wait_bucket(load, history),
            "typical_run_seconds": rounded_seconds(history.run_p50) if history else None,
            "slow_run_seconds": rounded_seconds(history.run_p90) if history else None,
            "gpu_hot": hot,
        }
