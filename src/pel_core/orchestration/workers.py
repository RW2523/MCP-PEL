"""Job workers the operator can see and steer (E6, ADR-0028: actions 83, 84, 87, 88, 90).

Workers run one set per reviewed pool (E2, ADR-0021), in both standalone and orchestrated mode:
one job lifecycle, never a second queue. The operator steers them only through console requests
that the gateway carries out (``CommandRunner``):

- ``scale_workers(pool, n)``: the first ``n`` workers of the pool claim jobs, the rest wait.
  ``n`` is at most the pool file's ``workers``: the reviewed file stays the ceiling.
- ``drain_worker(name)``: that worker finishes its current job, then claims nothing more.
- ``restart_worker(name)``: after its current job, the worker is rebuilt from scratch; it ends
  that worker's drain, but never lifts it above its pool's scaled count.

A running job is never cut short by any of them. The settings are kept in
``pel.worker_controls`` and applied again when the workers start, so a restart of the gateway
or of the worker process keeps them. Each worker's state and counts are published to
``pel.worker_status`` for the console; nothing in them names a person, prompt or result.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import Engine, text

from pel_core.clock import Clock

NAME = re.compile(r"^[a-z][a-z0-9-]{0,63}$")


@dataclass
class Slot:
    name: str
    pool: str | None
    index: int
    drained: bool = False
    """Drained by the operator (until a restart)."""
    restart: bool = False
    busy_since: float | None = None
    jobs_done: int = 0
    jobs_failed: int = 0
    restarts: int = 0
    busy_seconds: float = 0.0
    started_at: datetime | None = None


@dataclass
class WorkerControl:
    engine: Engine | None
    clock: Clock
    gateway_id: str
    slots: dict[str, Slot] = field(default_factory=dict)
    active: dict[str, int] = field(default_factory=dict)
    """Per pool: how many of its workers claim jobs (absent: all of them)."""
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, name: str, pool: str | None, index: int) -> Slot:
        if not NAME.fullmatch(name):
            raise ValueError(f"bad worker name: {name}")
        slot = Slot(name, pool, index, started_at=self.clock())
        with self._lock:
            self.slots[name] = slot
        return slot

    def _claims(self, slot: Slot) -> bool:
        limit = self.active.get(slot.pool or "")
        return not slot.drained and (limit is None or slot.index <= limit)

    # --- used by the worker loop ------------------------------------------------------------------

    def may_claim(self, name: str) -> bool:
        with self._lock:
            return self._claims(self.slots[name])

    def take_restart(self, name: str) -> bool:
        with self._lock:
            slot = self.slots[name]
            if not slot.restart:
                return False
            slot.restart = False
            slot.restarts += 1
        return True

    def busy(self, name: str) -> None:
        with self._lock:
            self.slots[name].busy_since = time.monotonic()

    def idle(self, name: str, outcome: str | None) -> None:
        """After a claim attempt: ``outcome`` is the job's state, or None if nothing was run."""
        with self._lock:
            slot = self.slots[name]
            if slot.busy_since is not None and outcome is not None:
                slot.busy_seconds += time.monotonic() - slot.busy_since
                if outcome == "succeeded":
                    slot.jobs_done += 1
                elif outcome in ("failed", "timed_out"):
                    slot.jobs_failed += 1
            slot.busy_since = None

    # --- operator requests (via CommandRunner) ----------------------------------------------------

    def scale(self, pool: str, count: int) -> str:
        with self._lock:
            size = sum(1 for s in self.slots.values() if s.pool == pool)
            if not size:
                return "unknown_pool"
            if not 0 <= count <= size:
                return "above_pool_file"
            self.active[pool] = count
        self._save("pool", pool, active=count)
        return "scaled"

    def drain(self, name: str) -> str:
        with self._lock:
            slot = self.slots.get(name)
            if slot is None:
                return "unknown_worker"
            slot.drained = True
        self._save("worker", name, drained=True)
        return "draining"

    def request_restart(self, name: str) -> str:
        with self._lock:
            slot = self.slots.get(name)
            if slot is None:
                return "unknown_worker"
            slot.restart, slot.drained = True, False
        self._save("worker", name, drained=False)
        return "restart_requested"

    # --- persistence ------------------------------------------------------------------------------

    def _save(self, kind: str, name: str, *, active: int | None = None,
              drained: bool | None = None) -> None:  # fmt: skip
        if self.engine is None:
            return
        with self.engine.begin() as db:
            db.execute(text(
                "INSERT INTO pel.worker_controls (kind, name, active, drained, updated_at) "
                "VALUES (:k, :n, :a, :d, :now) ON CONFLICT (kind, name) DO UPDATE SET "
                "active = :a, drained = :d, updated_at = :now"
            ), {"k": kind, "n": name, "a": active, "d": drained, "now": self.clock()})  # fmt: skip

    def load(self) -> None:
        """Apply the saved settings to the workers that exist now. A saved count above a pool's
        current size (the pool file shrank) is capped at that size."""
        if self.engine is None:
            return
        with self.engine.connect() as db:
            rows = db.execute(text(
                "SELECT kind, name, active, drained FROM pel.worker_controls")).all()  # fmt: skip
        with self._lock:
            sizes: dict[str, int] = {}
            for slot in self.slots.values():
                sizes[slot.pool or ""] = sizes.get(slot.pool or "", 0) + 1
            for row in rows:
                if row.kind == "pool" and row.name in sizes:
                    self.active[row.name] = min(int(row.active), sizes[row.name])
                elif row.kind == "worker" and row.name in self.slots:
                    self.slots[row.name].drained = bool(row.drained)

    # --- publishing -------------------------------------------------------------------------------

    def snapshot(self) -> list[dict[str, object]]:
        with self._lock:
            now = time.monotonic()
            return [{
                "name": s.name, "pool": s.pool,
                "state": "busy" if s.busy_since is not None
                         else "idle" if self._claims(s) else "draining",
                "jobs_done": s.jobs_done, "jobs_failed": s.jobs_failed, "restarts": s.restarts,
                "busy_seconds": s.busy_seconds + (now - s.busy_since if s.busy_since else 0.0),
                "started_at": s.started_at,
            } for s in self.slots.values()]  # fmt: skip

    def publish(self, stopped: bool = False) -> None:
        if self.engine is None:
            return
        rows = self.snapshot()
        now = self.clock()
        with self.engine.begin() as db:
            for row in rows:
                db.execute(text(
                    "INSERT INTO pel.worker_status (name, gateway_id, pool, state, jobs_done, "
                    "jobs_failed, restarts, busy_seconds, started_at, last_seen) VALUES (:name, "
                    ":gw, :pool, :state, :jobs_done, :jobs_failed, :restarts, :busy_seconds, "
                    ":started_at, :now) ON CONFLICT (name) DO UPDATE SET gateway_id = :gw, "
                    "pool = :pool, state = :state, jobs_done = :jobs_done, "
                    "jobs_failed = :jobs_failed, restarts = :restarts, "
                    "busy_seconds = :busy_seconds, started_at = :started_at, last_seen = :now"
                ), {**row, "state": "stopped" if stopped else row["state"], "gw": self.gateway_id,
                    "now": now})  # fmt: skip
