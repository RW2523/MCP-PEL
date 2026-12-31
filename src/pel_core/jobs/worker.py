"""A job worker: claim, heartbeat, run, report. Cancellation is cooperative.

Handlers receive a ``should_cancel`` callable and must check it between units of work. A handler's
exceptions become ``failed`` with the exception type only; nothing from the exception's message is
stored.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from pel_core.incidents import Incidents, SecurityIncident
from pel_core.jobs.grants import GrantIssuer, GrantVerifier, SignedGrant
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job, PostgresJobStore, StaleLease
from pel_core.resources import Reservation, ResourceLedger
from pel_core.sandbox.runner import SandboxFailed, SandboxRunner

_logger = logging.getLogger("pel.jobs")

JOB_MEMORY_MIB = {
    "generate_structured_output": 64,
    "mock_long_task": 64, "generate_text": 64, "ask": 64, "analyze_image": 128,
    "index_document": 128, "search_documents": 64, "answer_from_documents": 64,
    "build_knowledge_graph": 256, "answer_from_graph": 64,  # W3: chunks and facts in memory
    "summarize_documents": 64, "compare_documents": 64,  # ADR-0056
    "generate_video": 192, "generate_video_from_image": 192,  # W3: up to 16 MB of MP4 (base64)
    "generate_image": 128, "run_workflow": 64, "run_agent": 64, "apply_code_change": 64,
    "vision_session": 128, "send_agent_notification": 32,
    "analyze_document": 1024,  # F1: the confined reader's own memory cap (EXTRACT_MEMORY_MIB)
    "generate_embeddings": 64,
    "execute_browser_task": 64,
    "transcribe_audio": 3072, "generate_audio": 3072,  # A1: the confined step's own memory cap
    "voice_session": 3072,
    "analyze_video": 3072, "process_video": 3072,  # ADR-0051: the video step's own memory cap
    "invoke_private_api": 512,  # ADR-0052
    "benchmark_model": 128, "evaluate_model": 128,  # F2: four confined steps at once at most
}  # fmt: skip
"""Memory each job reserves for itself (estimates until measured on this Spark). An
application's own memory is reserved by the lifecycle manager when it starts."""

Handler = Callable[[Job, Callable[[], bool]], Mapping[str, Any]]
GrantedHandler = Callable[[Job, Callable[[], bool], SignedGrant], Mapping[str, Any]]

_SAVER: ContextVar[Callable[[Mapping[str, Any]], bool] | None] = ContextVar(
    "pel_checkpoint", default=None
)


_LIVE_GRANTS: dict[str, SignedGrant] = {}
"""The freshest re-authorized grant of each running job attempt, by the grant id its handler was
given (final stabilization). A job's first grant lives only as long as its lease (seconds); the
worker re-checks owner and policy every few seconds and issues a new one, and a confined adapter
step (ADR-0029) must present a grant that is valid *now*."""
_LIVE_LOCK = threading.Lock()


def current_grant(original: SignedGrant) -> SignedGrant:
    """The latest grant the worker re-issued for the job ``original`` was handed to, or
    ``original`` if there is none (outside a job, or a child grant of a workflow step, which is
    issued fresh for its step)."""
    with _LIVE_LOCK:
        return _LIVE_GRANTS.get(original.grant_id, original)


def save_checkpoint(data: Mapping[str, Any]) -> bool:
    """Save a checkpoint for the job attempt running in this thread (E2, ADR-0021).

    A long handler that can resume calls this between units of work and reads
    ``job.checkpoint`` when it starts. False means the attempt no longer holds its lease and
    nothing was written; outside a job attempt it raises."""
    saver = _SAVER.get()
    if saver is None:
        raise RuntimeError("save_checkpoint called outside a job attempt")
    return saver(data)


"""A handler that calls an adapter, which needs the verified grant (P4)."""

_CODE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")


class Unavailable(Exception):
    """A step could not produce a usable result (not a denial). Shared by the workflow engine,
    agents and ask (``pel_core.workflows.steps``)."""


class Canceled(Exception):
    """Raised by a handler that noticed ``should_cancel()``."""


class Deferred(Exception):
    """Raised by a handler that cannot run now (application starting elsewhere, backing off,
    memory short). The job goes back to the queue without spending an attempt."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason if _CODE.fullmatch(reason) else "deferred"


class HandlerFailed(Exception):
    """A handler's failure with a fixed, safe code (never a message from the backend)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code if _CODE.fullmatch(code) else "handler_failed"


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
    resources: ResourceLedger | None = None
    memory_mib: Mapping[str, int] = field(default_factory=lambda: dict(JOB_MEMORY_MIB))
    resource_wait: timedelta = timedelta(seconds=5)
    sandbox: SandboxRunner | None = None
    """When set, handlers run in the isolated executor (P3.7) instead of in this process."""
    reauthorize_every: float = 5.0
    """While a job runs, its owner and policy are re-checked this often (seconds). Revocation,
    expiry or a policy change stops the job and discards its result."""
    stopping: threading.Event | None = None
    """Set when the gateway closes (R5): a running job is stopped at once instead of renewing
    its lease until the process exits. Replayable work goes back to the queue; anything else
    fails as ``gateway_stopped`` and is never re-run."""
    granted_handlers: Mapping[str, GrantedHandler] = field(default_factory=dict)
    """Adapter-backed handlers; they receive the verified grant. The handler runs in this process,
    and each model, document or image step it makes runs in its own confined process
    (``IsolatedAdapter``, ADR-0029)."""
    pool: str | None = None
    """Claim only this pool's jobs, under the pool's running cap (E2, ADR-0021)."""
    can_claim: Callable[[], bool] | None = None
    """Asked before each claim; False while the pool's memory floor is not met (E2)."""
    incidents: Incidents | None = None
    """Severe violations (final stabilization): recorded, and the job is quarantined."""
    overheated: Callable[[], bool] | None = None
    """For a GPU pool: asked with every heartbeat; True stops the running job, which fails as
    ``overheated`` (heat guard, ``pel_core.system.heat``)."""

    emergency: Callable[[], bool] | None = None
    """Asked with every heartbeat: True when an emergency stop is in force. The job then stops
    even if nothing has reached its row yet (remediation 2026-12-31)."""

    def run_once(self) -> Job | None:
        if self.can_claim is not None and not self.can_claim():
            return None
        job = self.store.claim(
            self.worker_id, [*self.handlers, *self.granted_handlers], self.lease, pool=self.pool
        )
        if job is None:
            return None
        reservation = None
        if self.resources is not None:
            need = self.memory_mib.get(job.capability)
            if need is None:
                return self._refuse(job, "no_resource_profile")
            reservation = self.resources.reserve("job", job.id, need, self.lease * 2)
            if reservation is None:
                # Not enough memory now: back to the queue, attempt not spent.
                try:
                    return self.store.defer(
                        job, self.worker_id, self.resource_wait, "waiting_for_resources"
                    )
                except StaleLease:
                    return None
        try:
            return self._run_reserved(job, reservation)
        finally:
            if reservation is not None and self.resources is not None:
                self.resources.release(reservation)

    def _refuse(self, job: Job, error_code: str) -> Job | None:
        try:
            return self.store.finish(job, self.worker_id, JobState.FAILED, error_code=error_code)
        except StaleLease:
            return None

    def _run_reserved(self, job: Job, reservation: Reservation | None) -> Job | None:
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
        revoked = threading.Event()
        shutdown = threading.Event()
        hot = threading.Event()
        last_check = [time.monotonic()]

        def still_authorized() -> bool:
            if time.monotonic() - last_check[0] < self.reauthorize_every:
                return True
            last_check[0] = time.monotonic()
            try:
                fresh = self.issuer.issue(job, self.lease)
                if not self.verifier.verify(fresh, job) or fresh is None or grant is None:
                    return False
                with _LIVE_LOCK:
                    _LIVE_GRANTS[grant.grant_id] = fresh  # what confined steps present from now
                return True
            except Exception as error:
                # Fail closed: an authorization check that cannot run stops the job.
                _logger.warning("reauthorization failed: %s", type(error).__name__)
                return False

        def beat() -> None:
            while not stop.wait(self.heartbeat_every):
                try:
                    if self.stopping is not None and self.stopping.is_set():
                        shutdown.set()
                        cancel.set()
                    if not still_authorized():
                        revoked.set()
                        cancel.set()
                    if self.overheated is not None and self.overheated():
                        hot.set()
                        cancel.set()
                    if self.emergency is not None and self.emergency():
                        cancel.set()
                        self.store.ask_to_stop(job, self.worker_id, "emergency_stop")
                    if self.store.heartbeat(job, self.worker_id, self.lease):
                        cancel.set()
                    if reservation is not None and self.resources is not None:
                        self.resources.renew(reservation, self.lease * 2)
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
        deferred: str | None = None
        outcome: JobState = JobState.FAILED
        payload: dict[str, Any] | None = None
        error: str | None = "not_run"
        try:
            if grant is None:  # verified above; keeps the type checker honest
                raise RuntimeError("missing grant")

            def save(data: Mapping[str, Any]) -> bool:
                return self.store.save_checkpoint(job, self.worker_id, data)

            token = _SAVER.set(save)
            try:
                if job.capability in self.granted_handlers:
                    result: Mapping[str, Any] = self.granted_handlers[job.capability](
                        job, cancel.is_set, grant
                    )
                elif self.sandbox is not None:
                    result = self.sandbox.run(job, grant, self.issuer.public_key, cancel.is_set)
                else:
                    result = self.handlers[job.capability](job, cancel.is_set)
            finally:
                _SAVER.reset(token)
            outcome, payload, error = JobState.SUCCEEDED, dict(result), None
        except Deferred as wait:
            deferred = wait.reason
        except HandlerFailed as failure:
            outcome, payload, error = JobState.FAILED, None, failure.code
        except SandboxFailed as failure:
            if failure.code == "canceled" and cancel.is_set() and not lost.is_set():
                outcome, payload, error = JobState.CANCELED, None, "canceled"
            else:
                outcome, payload, error = JobState.FAILED, None, failure.code
        except SecurityIncident as incident:
            # Severe: fail closed, record it with codes only, quarantine the job and its files.
            outcome, payload, error = JobState.FAILED, None, "quarantined"
            if self.incidents is not None:
                self.incidents.record(incident.kind, incident.reason, capability=job.capability,
                                      job_id=job.id, tenant_id=job.tenant_id)  # fmt: skip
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
            if grant is not None:
                with _LIVE_LOCK:
                    _LIVE_GRANTS.pop(grant.grant_id, None)
        if revoked.is_set():
            # Authorization ended while it ran: whatever it produced is discarded.
            deferred = None
            outcome, payload, error = JobState.FAILED, None, "not_authorized"
        elif hot.is_set() and outcome is not JobState.SUCCEEDED:
            # Stopped before the Spark overheated: never re-run on its own (it would heat again).
            deferred = None
            outcome, payload, error = JobState.FAILED, None, "overheated"
        elif shutdown.is_set() and outcome is not JobState.SUCCEEDED:
            # The gateway is closing (R5): safe work waits for the next gateway; work that may
            # already have released, stored or sent something is not repeated.
            if job.side_effect == "none" and self.store.replayable(job.capability):
                deferred = "gateway_stopped"
            else:
                deferred = None
                outcome, payload, error = JobState.FAILED, None, "gateway_stopped"
        if lost.is_set():
            return None  # someone else owns it now; reporting would be refused anyway
        try:
            if deferred is not None:
                return self.store.defer(job, self.worker_id, self.resource_wait, deferred)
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
