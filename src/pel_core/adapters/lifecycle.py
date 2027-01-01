"""Application lifecycle (blueprint 13.1): states, legal transitions, ensure_ready and leases.

``ensure_ready`` is idempotent and safe under concurrency: a per-application lock makes sure only
one caller ever starts an instance, and every caller that gets a ready instance holds a
reference-counted lease. An application is stopped only when nobody holds a lease and it has been
idle longer than its manifest allows. Start failures back off exponentially and stop for good
after ``max_restarts``; an incompatible application is never started at all.

With a state store (P4.3) every transition is also written to PostgreSQL, and ``recover`` (run
once when a gateway starts) stops applications a crashed predecessor left running and releases
their memory. One gateway process controls the applications at a time.

An application is started only after its ``starting`` is stored, so a crashed gateway never leaves
one running that nobody knows of. Any later write that fails is kept and written again: the
database being away for a moment never leaves an application in a state it cannot leave
(remediation 2026-12-31).
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from pel_core.adapters.base import ApplicationAdapter
from pel_core.clock import Clock
from pel_core.resources import Reservation, ResourceLedger

if TYPE_CHECKING:
    from pel_core.adapters.state_store import AppStateStore

_logger = logging.getLogger("pel.lifecycle")
APP_RESERVATION = timedelta(minutes=10)
"""Reservation lifetime for a running application; renewed while it runs."""
EVICTION_RETRIES = 10
EVICTION_WAIT_SECONDS = 2.0
FAILED_COOLDOWN = timedelta(minutes=10)
"""A failed application gets one more start after this long (R17), never a crash loop."""
EMERGENCY_WAIT_SECONDS = 30.0
"""How long an emergency stop keeps asking an application that is still starting to stop."""
UNLOAD_WAIT_SECONDS = 2.0
INCOMPATIBLE_RECHECK = timedelta(seconds=60)
"""An incompatible application is checked again at most this often (R17), e.g. after a missing
checkpoint is restored, instead of only after a gateway restart."""


class AppState(StrEnum):
    REGISTERED = "registered"
    INCOMPATIBLE = "incompatible"
    STARTING = "starting"
    READY = "ready"
    UNHEALTHY = "unhealthy"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"


_ALLOWED = MappingProxyType(
    {
        AppState.REGISTERED: frozenset({AppState.STARTING, AppState.INCOMPATIBLE}),
        AppState.STOPPED: frozenset({AppState.STARTING, AppState.INCOMPATIBLE}),
        AppState.STARTING: frozenset({AppState.READY, AppState.UNHEALTHY, AppState.FAILED}),
        AppState.READY: frozenset({AppState.STOPPING, AppState.UNHEALTHY}),
        AppState.UNHEALTHY: frozenset({AppState.STARTING, AppState.STOPPING, AppState.FAILED}),
        AppState.STOPPING: frozenset({AppState.STOPPED, AppState.FAILED}),
        # R17: neither is permanent any more; both are retried, rarely and deliberately.
        AppState.INCOMPATIBLE: frozenset({AppState.STARTING}),
        AppState.FAILED: frozenset({AppState.STARTING, AppState.INCOMPATIBLE}),
    }
)


_RUNNING = frozenset({AppState.STARTING, AppState.READY, AppState.UNHEALTHY, AppState.STOPPING})


class IllegalAppTransition(ValueError):
    pass


class NotReady(Exception):
    """The application cannot be made ready now. Carries a safe reason only."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def check_app_transition(current: AppState, target: AppState) -> None:
    if target not in _ALLOWED.get(current, frozenset()):
        raise IllegalAppTransition(f"{current.value} -> {target.value}")


@dataclass(frozen=True)
class Lease:
    app_id: str
    lease_id: str
    holder: str


@dataclass
class _App:
    adapter: ApplicationAdapter
    state: AppState = AppState.REGISTERED
    leases: dict[str, Lease] = field(default_factory=dict)
    last_used: datetime | None = None
    failures: int = 0
    not_before: datetime | None = None
    starts: int = 0
    history: list[tuple[AppState, AppState]] = field(default_factory=list)
    reservation: Reservation | None = None
    unloaded: bool = False
    """An operator unloaded it: it is not kept loaded again until a job uses it (ADR-0061)."""
    unsaved: list[tuple[AppState | None, AppState, str]] = field(default_factory=list)
    """Transitions the state store has not accepted yet, oldest first."""
    lock: threading.Lock = field(default_factory=threading.Lock)


class LifecycleManager:
    def __init__(
        self,
        adapters: Mapping[str, ApplicationAdapter],
        clock: Clock,
        resources: ResourceLedger | None = None,
        state_store: AppStateStore | None = None,
    ) -> None:
        self._resources = resources
        self._store = state_store
        self.controller_id = f"gw-{secrets.token_hex(6)}"
        self._apps = {app_id: _App(adapter) for app_id, adapter in adapters.items()}
        for app_id, app in self._apps.items():
            if app.adapter.manifest().id != app_id:
                raise ValueError("adapter registered under a different id than its manifest")
        self._clock = clock
        self._waiting: dict[str, list[str]] = {}  # holder -> applications
        self._waiting_lock = threading.Lock()  # never held while an application starts
        self._kept: set[str] = set()
        self.halted: Callable[[], bool] = lambda: False
        """Set by the gateway: True while an emergency stop is in force; nothing starts then."""

    # --- inspection ----------------------------------------------------------------

    def has(self, app_id: str) -> bool:
        return app_id in self._apps

    def adapter(self, app_id: str) -> ApplicationAdapter:
        """The registered adapter. Use it only while holding a lease from ``ensure_ready``."""
        app = self._apps.get(app_id)
        if app is None:
            raise NotReady("unknown_application")
        return app.adapter

    def state(self, app_id: str) -> AppState:
        return self._apps[app_id].state

    def outlook(self, app_id: str) -> tuple[str, str]:
        """(``ready`` | ``cold`` | ``unavailable``, reason) for planning (E7). A forecast only:
        ``ensure_ready`` still decides, and may evict idle applications to make room."""
        app = self._apps[app_id]
        now = self._clock()
        with app.lock:
            if app.state is AppState.READY:
                return "ready", "ready"
            if app.state in (AppState.FAILED, AppState.INCOMPATIBLE):
                if app.not_before is None or now < app.not_before:
                    return "unavailable", app.state.value
            elif app.not_before is not None and now < app.not_before:
                return "unavailable", "backing_off"
            if app.state in (AppState.STARTING, AppState.STOPPING, AppState.UNHEALTHY):
                return "cold", app.state.value
            if self._resources is not None:
                need = max(1, int(app.adapter.manifest().resources.peak_memory_gib * 1024))
                evictable = any(
                    other.state is AppState.READY and not other.leases
                    for other_id, other in self._apps.items() if other_id != app_id
                )  # fmt: skip
                if not evictable and not self._resources.would_fit(need):
                    return "unavailable", "insufficient_resources"
            return "cold", app.state.value

    def waits_for_start(self, holder: str) -> bool:
        """Whether this holder (a job) is now waiting for an application to become ready."""
        with self._waiting_lock:
            wanted = list(self._waiting.get(holder, ()))
        return any(self._apps[app_id].state is not AppState.READY for app_id in wanted)

    @contextmanager
    def _marked_waiting(self, holder: str, app_id: str) -> Iterator[None]:
        with self._waiting_lock:
            self._waiting.setdefault(holder, []).append(app_id)
        try:
            yield
        finally:
            with self._waiting_lock:
                self._waiting[holder].remove(app_id)
                if not self._waiting[holder]:
                    del self._waiting[holder]

    def keep(self, app_id: str) -> None:
        """Never stop this application for being idle (ADR-0061). It still makes room for
        another one, and an operator's unload and an emergency stop still end it."""
        if app_id not in self._apps:
            raise ValueError("unknown application")
        self._kept.add(app_id)

    def unloaded_by_operator(self, app_id: str) -> bool:
        return self._apps[app_id].unloaded

    def active_leases(self, app_id: str) -> int:
        return len(self._apps[app_id].leases)

    def starts(self, app_id: str) -> int:
        return self._apps[app_id].starts

    def history(self, app_id: str) -> list[tuple[AppState, AppState]]:
        return list(self._apps[app_id].history)

    # --- transitions -----------------------------------------------------------------

    def _move(self, app: _App, target: AppState, reason: str | None = None) -> None:
        check_app_transition(app.state, target)
        source = app.state
        # Memory first: if the write below fails, this process still knows the truth about the
        # instance (a failed write must never leave it in a state it cannot leave).
        app.history.append((source, target))
        app.state = target
        if target is AppState.FAILED:
            app.not_before = self._clock() + FAILED_COOLDOWN
        elif target is AppState.INCOMPATIBLE:
            app.not_before = self._clock() + INCOMPATIBLE_RECHECK
        self._persist(app, source, target, reason or f"to_{target.value}")

    def _persist(self, app: _App, source: AppState | None, target: AppState, reason: str) -> None:
        """Store a transition that has already happened; one the store refuses is kept for later."""
        if self._store is None:
            return
        app.unsaved.append((source, target, reason))
        self._save(app)

    def _save(self, app: _App) -> bool:
        """Write what is still unsaved, in order. False if the store does not answer."""
        while app.unsaved:
            try:
                self._write(app, *app.unsaved[0])
            except Exception as error:
                _logger.warning("application state not stored yet: %s", type(error).__name__)
                return False
            app.unsaved.pop(0)
        return True

    def _write(self, app: _App, source: AppState | None, target: AppState, reason: str) -> None:
        if self._store is None:
            return
        self._store.record(
            app.adapter.manifest().id,
            source,
            target,
            controller_id=self.controller_id,
            reason=reason,
            reservation_id=app.reservation.id if app.reservation is not None else None,
            failures=app.failures,
        )

    def recover(self) -> list[str]:
        """Run once when a gateway starts, before any lease. Stops every application that the
        stored state says was running, or that answers its health check, releases memory
        reserved for it, and records why. Never adopts a leftover instance: a container that
        survived a crash can't be shown to be the reviewed profile. Returns the apps stopped."""
        stopped = []
        for app_id, app in self._apps.items():
            with app.lock:
                stored = self._store.load(app_id) if self._store is not None else None
                was_running = stored is not None and stored.state in _RUNNING
                try:
                    answering = app.adapter.health().healthy
                except Exception:
                    answering = False
                if not (was_running or answering):
                    continue
                self._stop_quietly(app)
                if self._resources is not None:
                    self._resources.release_holder("app", app_id, "recovered_after_restart")
                self._persist(
                    app,
                    stored.state if stored is not None else None,
                    AppState.STOPPED,
                    "recovered_after_restart",
                )
                app.history.append((app.state, AppState.STOPPED))
                app.state = AppState.STOPPED
                stopped.append(app_id)
        return stopped

    def _backoff(self, failures: int) -> timedelta:
        return timedelta(seconds=min(2 ** min(failures, 10), 300))

    # --- leases ------------------------------------------------------------------------

    def ensure_ready(self, app_id: str, holder: str, *, evict: bool = True) -> Lease:
        """Return a lease on a ready, healthy instance, starting it at most once. With
        ``evict=False`` no other application is stopped to make room for it."""
        app = self._apps.get(app_id)
        if app is None:
            raise NotReady("unknown_application")
        if self.halted():
            raise NotReady("emergency_stop")
        with self._marked_waiting(holder, app_id), app.lock:
            if app.state is AppState.READY and not app.adapter.health().healthy:
                self._move(app, AppState.UNHEALTHY)
            if app.state is not AppState.READY:
                self._start(app, evict=evict)
            app.unloaded = False
            lease = Lease(app_id, f"lease-{secrets.token_hex(8)}", holder)
            app.leases[lease.lease_id] = lease
            app.last_used = self._clock()
            return lease

    def _start(self, app: _App, *, evict: bool = True) -> None:
        manifest = app.adapter.manifest()
        now = self._clock()
        if self.halted():
            raise NotReady("emergency_stop")
        if app.state in (AppState.FAILED, AppState.INCOMPATIBLE):
            if app.not_before is not None and now < app.not_before:
                raise NotReady(app.state.value)
            if app.state is AppState.FAILED:
                # One more start after the cool-down: clear any leftover first, and allow no
                # further restarts if this one fails too.
                self._stop_quietly(app)
                app.failures = manifest.lifecycle.max_restarts
        elif app.not_before is not None and now < app.not_before:
            raise NotReady("backing_off")
        if app.state in (AppState.REGISTERED, AppState.STOPPED, AppState.INCOMPATIBLE,
                         AppState.FAILED):  # fmt: skip
            report = app.adapter.check_compatibility()
            if not report.compatible:
                if app.state is AppState.INCOMPATIBLE:
                    app.not_before = now + INCOMPATIBLE_RECHECK
                else:
                    # From registered, stopped, or failed and now found incompatible (R48: that
                    # last move used to raise IllegalAppTransition on every call).
                    self._move(app, AppState.INCOMPATIBLE)
                raise NotReady("incompatible")
        if self._resources is not None and app.reservation is None:
            need = max(1, int(manifest.resources.peak_memory_gib * 1024))
            app.reservation = self._resources.reserve("app", manifest.id, need, APP_RESERVATION)
            if app.reservation is None and evict and self._evict_idle(keep=app):
                # Unified memory is shared: applications nobody holds make room. Freed memory
                # can take a moment to show in MemAvailable after a container exits.
                for _ in range(EVICTION_RETRIES):
                    app.reservation = self._resources.reserve(
                        "app", manifest.id, need, APP_RESERVATION
                    )
                    if app.reservation is not None:
                        break
                    time.sleep(EVICTION_WAIT_SECONDS)
            if app.reservation is None:
                raise NotReady("insufficient_resources")
        # Stored before anything runs: only then can the next gateway find it after a crash.
        check_app_transition(app.state, AppState.STARTING)
        try:
            if not self._save(app):
                raise NotReady("state_not_stored")
            self._write(app, app.state, AppState.STARTING, "to_starting")
        except Exception as error:
            self._release(app)
            if isinstance(error, NotReady):
                raise
            _logger.warning("application not started: %s", type(error).__name__)
            raise NotReady("state_not_stored") from None
        app.history.append((app.state, AppState.STARTING))
        app.state = AppState.STARTING
        app.starts += 1
        try:
            app.adapter.start()
            healthy = app.adapter.health().healthy
        except Exception:
            healthy = False
        if healthy and self.halted():  # an emergency stop came while it started
            healthy = False
            self._stop_quietly(app)
        if healthy:
            # Which configuration runs is part of the record (ADR-0059).
            running = getattr(app.adapter, "variant", None)
            self._move(app, AppState.READY, f"to_ready:{running}" if running else None)
            app.failures = 0
            app.not_before = None
            return
        app.failures += 1
        if app.failures > manifest.lifecycle.max_restarts:
            self._move(app, AppState.FAILED)
            self._stop_quietly(app)
            self._release(app)
            raise NotReady("failed")
        self._move(app, AppState.UNHEALTHY)
        app.not_before = now + self._backoff(app.failures)
        raise NotReady("start_failed")

    def _evict_idle(self, keep: _App) -> list[str]:
        """Stop other applications that nobody holds, to make memory for ``keep``. An
        application busy in another thread (its lock taken) is skipped, never waited for, so
        two starts can't deadlock on each other."""
        evicted = []
        for app_id, other in self._apps.items():
            if other is keep or not other.lock.acquire(blocking=False):
                continue
            try:
                if other.leases or other.state not in (AppState.READY, AppState.UNHEALTHY):
                    continue
                self._move(other, AppState.STOPPING, "evicted_for_memory")
                try:
                    other.adapter.stop()
                    self._move(other, AppState.STOPPED, "evicted_for_memory")
                except Exception:
                    self._move(other, AppState.FAILED, "stop_failed")
                self._release(other)
                evicted.append(app_id)
            finally:
                other.lock.release()
        return evicted

    def release(self, lease: Lease, *, abandoned: bool = False) -> None:
        """``abandoned``: the job ended without the application's answer (cancelled, timed out,
        failed), so it may still be working for nobody. If the adapter can tell (``idle``) and
        nobody else holds the application, it is then stopped."""
        app = self._apps[lease.app_id]
        with app.lock:
            if app.leases.pop(lease.lease_id, None) is None:
                return
            app.last_used = self._clock()
            idle = getattr(app.adapter, "idle", None) if abandoned else None
            if idle is None or app.leases or app.state is not AppState.READY or idle():
                return
            _logger.warning("%s still worked for an ended job; stopping it", lease.app_id)
            self._stop_locked(app, "abandoned_work")

    def reap_idle(self) -> list[str]:
        """Stop ready applications nobody holds that have been idle past their timeout."""
        stopped = []
        now = self._clock()
        for app_id, app in self._apps.items():
            # An application that is starting holds its lock for minutes: it is not idle, and the
            # others must not wait for it.
            if not app.lock.acquire(blocking=False):
                continue
            try:
                self._save(app)
                if app.leases or app.state not in (AppState.READY, AppState.UNHEALTHY):
                    continue
                idle = timedelta(seconds=app.adapter.manifest().lifecycle.idle_timeout_seconds)
                recent = app.last_used is not None and now - app.last_used < idle
                if app.state is AppState.READY and (recent or app_id in self._kept):
                    continue  # an unhealthy instance nobody holds is stopped at once
                if self._stop_locked(app):
                    stopped.append(app_id)
            finally:
                app.lock.release()
        return stopped

    def unload(self, app_id: str) -> Literal["stopped", "busy", "not_running", "unknown", "failed"]:
        """Stop one application now, on an operator's request (E1.3). Never while a job holds
        it: the operator waits or cancels the job; a lease is never cut short here."""
        app = self._apps.get(app_id)
        if app is None:
            return "unknown"
        if not app.lock.acquire(timeout=UNLOAD_WAIT_SECONDS):
            return "busy"  # it is starting or stopping
        try:
            if app.leases:
                return "busy"
            if app.state not in (AppState.READY, AppState.UNHEALTHY):
                return "not_running"
            app.unloaded = True
            return "stopped" if self._stop_locked(app, "operator_unload") else "failed"
        finally:
            app.lock.release()

    def _stop_locked(self, app: _App, reason: str | None = None) -> bool:
        """Stop an application whose lock the caller holds; its reservation ends either way."""
        self._move(app, AppState.STOPPING, reason)
        try:
            app.adapter.stop()
            self._move(app, AppState.STOPPED, reason)
            return True
        except Exception:
            self._move(app, AppState.FAILED)
            return False
        finally:
            self._release(app)

    def stop_all(self) -> list[str]:
        """Stop every application this manager started (gateway shutdown). Leases end with it."""
        stopped = []
        for app_id, app in self._apps.items():
            with app.lock:
                if app.state not in (AppState.READY, AppState.UNHEALTHY):
                    continue
                app.leases.clear()
                if self._stop_locked(app):
                    stopped.append(app_id)
        return stopped

    def emergency_stop(self) -> list[str]:
        """Stop every application now, also one that is still starting. A start holds the
        application's lock for minutes, so its instance is stopped from here first; the start
        then ends by itself. Bounded, and safe to repeat."""
        stopped, busy = [], []
        for app_id, app in self._apps.items():
            if not app.lock.acquire(blocking=False):
                busy.append(app_id)
                continue
            try:
                if self._halt_locked(app):
                    stopped.append(app_id)
            finally:
                app.lock.release()
        deadline = time.monotonic() + EMERGENCY_WAIT_SECONDS
        for app_id in busy:
            app = self._apps[app_id]
            while True:
                self._stop_quietly(app)
                if app.lock.acquire(timeout=1.0):
                    try:
                        self._halt_locked(app)
                    finally:
                        app.lock.release()
                    break
                if time.monotonic() >= deadline:
                    _logger.warning("%s was stopped but its start has not ended yet", app_id)
                    break
            stopped.append(app_id)
        return stopped

    def _halt_locked(self, app: _App) -> bool:
        if app.state not in (AppState.READY, AppState.UNHEALTHY):
            return False
        app.leases.clear()
        return self._stop_locked(app, "emergency_stop")

    def _release(self, app: _App) -> None:
        """End the reservation of an application that no longer runs. If the ledger does not
        answer, the reservation stays noted here and is released with the next renewal."""
        if self._resources is None or app.reservation is None:
            return
        try:
            self._resources.release(app.reservation, "app_stopped")
        except Exception as error:
            _logger.warning("memory not released yet: %s", type(error).__name__)
            return
        app.reservation = None

    def renew_reservations(self) -> None:
        """Keep running applications' reservations alive (call periodically)."""
        if self._resources is None:
            return
        for app_id, app in self._apps.items():
            if not app.lock.acquire(blocking=False):
                # Starting: keep its memory reserved without waiting for it.
                held = app.reservation
                if held is not None:
                    self._resources.renew(held, APP_RESERVATION)
                continue
            try:
                if app.reservation is None:
                    continue
                if app.state not in _RUNNING:
                    self._release(app)  # a release that failed earlier
                    continue
                if self._resources.renew(app.reservation, APP_RESERVATION):
                    continue
                # The reservation lapsed while the application kept running: account for it
                # again so admission does not over-commit memory.
                need = max(1, int(app.adapter.manifest().resources.peak_memory_gib * 1024))
                app.reservation = self._resources.reserve("app", app_id, need, APP_RESERVATION)
                if app.reservation is None:
                    _logger.warning("could not re-reserve memory for %s", app_id)
            finally:
                app.lock.release()

    @staticmethod
    def _stop_quietly(app: _App) -> None:
        try:
            app.adapter.stop()
        except Exception:
            return
