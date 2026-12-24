"""Operator commands, carried out by the gateway (E1.3, ADR-0020).

The console records a request in ``pel.operator_commands``; this runner, inside the gateway's
housekeeping, claims each pending request, carries it out with the gateway's own components and
records the result. The console never stops a container or deletes a file itself.

- ``unload_app``: stop one application now, through the lifecycle manager. Refused while a job
  holds it (``busy``): a running job is never cut short by an unload.
- ``storage_cleanup``: run the artifact sweep (expired, orphaned and interrupted files) and the
  job-payload purge now, instead of at the next scheduled pass.
- ``scale_workers`` (a pool, ``amount``), ``drain_worker`` and ``restart_worker`` (a worker): the
  gateway's job workers (E6, ADR-0028, ``pel_core.orchestration.workers``). They take effect
  between jobs; the pool file's worker count stays the ceiling.

A request left pending longer than ``EXPIRY`` (for example because the gateway was stopped)
expires instead of running late.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import Engine, text

from pel_core.clock import Clock

if TYPE_CHECKING:
    from pel_core.adapters.lifecycle import LifecycleManager
    from pel_core.artifacts import ArtifactStore
    from pel_core.emergency import EmergencyState
    from pel_core.jobs.store import PostgresJobStore
    from pel_core.orchestration.workers import WorkerControl

_logger = logging.getLogger(__name__)

EXPIRY = timedelta(minutes=5)
WORKER_ACTIONS = frozenset({"scale_workers", "drain_worker", "restart_worker"})
BATCH = 10


@dataclass
class CommandRunner:
    engine: Engine
    clock: Clock
    lifecycle: LifecycleManager | None
    artifacts: ArtifactStore | None
    jobs: PostgresJobStore
    job_retention: timedelta
    workers: WorkerControl | None = None
    emergency: EmergencyState | None = None

    def run_pending(self) -> int:
        """Carry out pending requests; returns how many were finished."""
        now = self.clock()
        with self.engine.begin() as db:
            db.execute(text(
                "UPDATE pel.operator_commands SET status = 'expired', outcome = 'not_picked_up', "
                "finished_at = :now WHERE status = 'pending' AND requested_at < :cutoff"
            ), {"now": now, "cutoff": now - EXPIRY})  # fmt: skip
        finished = 0
        for _ in range(BATCH):
            with self.engine.begin() as db:
                row = db.execute(text(
                    "SELECT id, action, target, amount FROM pel.operator_commands "
                    "WHERE status = 'pending' ORDER BY requested_at LIMIT 1 "
                    "FOR UPDATE SKIP LOCKED"
                )).first()  # fmt: skip
                if row is None:
                    break
                status, outcome, counts = self._carry_out(row.action, row.target, row.amount)
                db.execute(text(
                    "UPDATE pel.operator_commands SET status = :s, outcome = :o, "
                    "counts = CAST(:c AS jsonb), finished_at = :now WHERE id = :id"
                ), {"s": status, "o": outcome, "c": _json(counts), "now": self.clock(),
                    "id": row.id})  # fmt: skip
                finished += 1
                _logger.info("operator command %s %s: %s", row.action, status, outcome)
        return finished

    def _carry_out(
        self, action: str, target: str, amount: int | None = None
    ) -> tuple[str, str, dict[str, int] | None]:
        try:
            if action in WORKER_ACTIONS:
                if self.workers is None:
                    return "refused", "no_workers", None
                if action == "scale_workers":
                    outcome = self.workers.scale(target, amount if amount is not None else -1)
                    return ("done" if outcome == "scaled" else "refused"), outcome, None
                outcome = (self.workers.drain(target) if action == "drain_worker"
                           else self.workers.request_restart(target))  # fmt: skip
                return ("refused" if outcome == "unknown_worker" else "done"), outcome, None
            if action == "emergency_stop":  # F1: stop everything MCP-PEL runs, now
                if self.emergency is None:
                    return "refused", "no_emergency_state", None
                self.emergency.set("gateway:command")
                ended = self.jobs.cancel_all("emergency_stop")
                stopped = self.lifecycle.stop_all() if self.lifecycle is not None else []
                return "done", "stopped", ended | {"apps_stopped": len(stopped)}
            if action == "unload_app":
                if self.lifecycle is None or not self.lifecycle.has(target):
                    return "refused", "unknown_app", None
                result = self.lifecycle.unload(target)
                status = {"stopped": "done", "failed": "failed"}.get(result, "refused")
                return status, result, None
            if action == "storage_cleanup":
                counts: dict[str, int] = {}
                if self.artifacts is not None:
                    counts |= {f"artifacts_{k}": v for k, v in self.artifacts.sweep().items()}
                counts["job_payloads_purged"] = self.jobs.purge_payloads(self.job_retention)
                return "done", "cleaned", counts
            return "refused", "unknown_action", None
        except Exception as error:  # recorded as failed; the type only, never a message
            _logger.warning("operator command %s failed: %s", action, type(error).__name__)
            return "failed", "error", None


def _json(counts: dict[str, Any] | None) -> str | None:
    return None if counts is None else json.dumps(counts)
