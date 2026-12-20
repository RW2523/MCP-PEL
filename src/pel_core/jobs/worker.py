"""A job worker: claim, heartbeat, run, report. Cancellation is cooperative.

Handlers receive a ``should_cancel`` callable and must check it between units of work. A handler's
exceptions become ``failed`` with the exception type only; nothing from the exception's message is
stored.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pel_core.jobs.grants import GrantIssuer, GrantVerifier
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job, PostgresJobStore, StaleLease

_logger = logging.getLogger("pel.jobs")

Handler = Callable[[Job, Callable[[], bool]], Mapping[str, Any]]


class Canceled(Exception):
    """Raised by a handler that noticed ``should_cancel()``."""


@dataclass
class Worker:
    """Runs one job attempt at a time. Nothing runs without a verified execution grant (P3.3)."""

    store: PostgresJobStore
    worker_id: str
    handlers: Mapping[str, Handler]
    issuer: GrantIssuer
    verifier: GrantVerifier
    lease: timedelta = timedelta(seconds=10)
    heartbeat_every: float = 2.0

    def run_once(self) -> Job | None:
        job = self.store.claim(self.worker_id, list(self.handlers), self.lease)
        if job is None:
            return None
        grant = self.issuer.issue(job, self.lease)
        if not self.verifier.verify(grant, job):
            # Reauthorization failed (owner, device, grant or policy changed): never retried.
            try:
                return self.store.finish(
                    job, self.worker_id, JobState.FAILED, error_code="not_authorized"
                )
            except StaleLease:
                return None
        cancel = threading.Event()
        lost = threading.Event()
        stop = threading.Event()

        def beat() -> None:
            while not stop.wait(self.heartbeat_every):
                try:
                    if self.store.heartbeat(job, self.worker_id, self.lease):
                        cancel.set()
                except StaleLease:
                    lost.set()
                    cancel.set()
                    return
                except Exception as error:
                    # A transient database error. Keep beating; if the lease is lost the next
                    # heartbeat or the final report will say so.
                    _logger.warning("heartbeat failed: %s", type(error).__name__)

        thread = threading.Thread(target=beat, daemon=True)
        thread.start()
        try:
            result = self.handlers[job.capability](job, cancel.is_set)
            outcome, payload, error = JobState.SUCCEEDED, dict(result), None
        except Canceled:
            # Only a requested cancellation ends as canceled; a handler that stops on its own
            # has failed.
            if cancel.is_set() and not lost.is_set():
                outcome, payload, error = JobState.CANCELED, None, "canceled"
            else:
                outcome, payload, error = JobState.FAILED, None, "stopped_without_request"
        except Exception as failure:
            outcome, payload, error = JobState.FAILED, None, type(failure).__name__[:64]
        finally:
            stop.set()
            thread.join(timeout=5)
        if lost.is_set():
            return None  # someone else owns it now; reporting would be refused anyway
        try:
            return self.store.finish(job, self.worker_id, outcome, result=payload, error_code=error)
        except StaleLease:
            return None


def mock_long_task(job: Job, should_cancel: Callable[[], bool]) -> Mapping[str, Any]:
    """The P3 mock capability: waits ``duration_ms`` in 20 ms steps, then returns ``value``.
    Touches no data and no network."""
    duration = int(job.request.get("duration_ms", 100))
    deadline = time.monotonic() + duration / 1000
    while time.monotonic() < deadline:
        if should_cancel():
            raise Canceled
        time.sleep(0.02)
    return {"value": int(job.request.get("value", 42))}
