"""Application lifecycle (blueprint 13.1): states, legal transitions, ensure_ready and leases.

``ensure_ready`` is idempotent and safe under concurrency: a per-application lock makes sure only
one caller ever starts an instance, and every caller that gets a ready instance holds a
reference-counted lease. An application is stopped only when nobody holds a lease and it has been
idle longer than its manifest allows. Start failures back off exponentially and stop for good
after ``max_restarts``; an incompatible application is never started at all.

State lives in this process for now (one gateway process). It moves to PostgreSQL with the first
real adapters (P4), so that a restart cannot forget a running instance.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from types import MappingProxyType

from pel_core.adapters.base import ApplicationAdapter
from pel_core.clock import Clock
from pel_core.resources import Reservation, ResourceLedger

APP_RESERVATION = timedelta(minutes=10)
"""Reservation lifetime for a running application; renewed while it runs."""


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
    }
)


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
    lock: threading.Lock = field(default_factory=threading.Lock)


class LifecycleManager:
    def __init__(
        self,
        adapters: Mapping[str, ApplicationAdapter],
        clock: Clock,
        resources: ResourceLedger | None = None,
    ) -> None:
        self._resources = resources
        self._apps = {app_id: _App(adapter) for app_id, adapter in adapters.items()}
        for app_id, app in self._apps.items():
            if app.adapter.manifest().id != app_id:
                raise ValueError("adapter registered under a different id than its manifest")
        self._clock = clock

    # --- inspection ----------------------------------------------------------------

    def adapter(self, app_id: str) -> ApplicationAdapter:
        """The registered adapter. Use it only while holding a lease from ``ensure_ready``."""
        app = self._apps.get(app_id)
        if app is None:
            raise NotReady("unknown_application")
        return app.adapter

    def state(self, app_id: str) -> AppState:
        return self._apps[app_id].state

    def active_leases(self, app_id: str) -> int:
        return len(self._apps[app_id].leases)

    def starts(self, app_id: str) -> int:
        return self._apps[app_id].starts

    def history(self, app_id: str) -> list[tuple[AppState, AppState]]:
        return list(self._apps[app_id].history)

    # --- transitions -----------------------------------------------------------------

    def _move(self, app: _App, target: AppState) -> None:
        check_app_transition(app.state, target)
        app.history.append((app.state, target))
        app.state = target

    def _backoff(self, failures: int) -> timedelta:
        return timedelta(seconds=min(2 ** min(failures, 10), 300))

    # --- leases ------------------------------------------------------------------------

    def ensure_ready(self, app_id: str, holder: str) -> Lease:
        """Return a lease on a ready, healthy instance, starting it at most once."""
        app = self._apps.get(app_id)
        if app is None:
            raise NotReady("unknown_application")
        with app.lock:
            if app.state is AppState.READY and not app.adapter.health().healthy:
                self._move(app, AppState.UNHEALTHY)
            if app.state is not AppState.READY:
                self._start(app)
            lease = Lease(app_id, f"lease-{secrets.token_hex(8)}", holder)
            app.leases[lease.lease_id] = lease
            app.last_used = self._clock()
            return lease

    def _start(self, app: _App) -> None:
        manifest = app.adapter.manifest()
        if app.state in (AppState.FAILED, AppState.INCOMPATIBLE):
            raise NotReady(app.state.value)
        now = self._clock()
        if app.not_before is not None and now < app.not_before:
            raise NotReady("backing_off")
        if app.state in (AppState.REGISTERED, AppState.STOPPED):
            report = app.adapter.check_compatibility()
            if not report.compatible:
                self._move(app, AppState.INCOMPATIBLE)
                raise NotReady("incompatible")
        if self._resources is not None and app.reservation is None:
            need = max(1, int(manifest.resources.peak_memory_gib * 1024))
            app.reservation = self._resources.reserve("app", manifest.id, need, APP_RESERVATION)
            if app.reservation is None:
                raise NotReady("insufficient_resources")
        self._move(app, AppState.STARTING)
        app.starts += 1
        try:
            app.adapter.start()
            healthy = app.adapter.health().healthy
        except Exception:
            healthy = False
        if healthy:
            self._move(app, AppState.READY)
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

    def release(self, lease: Lease) -> None:
        app = self._apps[lease.app_id]
        with app.lock:
            if app.leases.pop(lease.lease_id, None) is not None:
                app.last_used = self._clock()

    def reap_idle(self) -> list[str]:
        """Stop ready applications nobody holds that have been idle past their timeout."""
        stopped = []
        now = self._clock()
        for app_id, app in self._apps.items():
            with app.lock:
                if app.state is not AppState.READY or app.leases:
                    continue
                idle = timedelta(seconds=app.adapter.manifest().lifecycle.idle_timeout_seconds)
                if app.last_used is not None and now - app.last_used < idle:
                    continue
                self._move(app, AppState.STOPPING)
                try:
                    app.adapter.stop()
                    self._move(app, AppState.STOPPED)
                    stopped.append(app_id)
                except Exception:
                    self._move(app, AppState.FAILED)
                self._release(app)
        return stopped

    def stop_all(self) -> list[str]:
        """Stop every application this manager started (gateway shutdown). Leases end with it."""
        stopped = []
        for app_id, app in self._apps.items():
            with app.lock:
                if app.state not in (AppState.READY, AppState.UNHEALTHY):
                    continue
                app.leases.clear()
                self._move(app, AppState.STOPPING)
                try:
                    app.adapter.stop()
                    self._move(app, AppState.STOPPED)
                    stopped.append(app_id)
                except Exception:
                    self._move(app, AppState.FAILED)
                self._release(app)
        return stopped

    def _release(self, app: _App) -> None:
        if self._resources is not None and app.reservation is not None:
            self._resources.release(app.reservation, "app_stopped")
            app.reservation = None

    def renew_reservations(self) -> None:
        """Keep running applications' reservations alive (call periodically)."""
        if self._resources is None:
            return
        for app in self._apps.values():
            with app.lock:
                if app.reservation is not None:
                    self._resources.renew(app.reservation, APP_RESERVATION)

    @staticmethod
    def _stop_quietly(app: _App) -> None:
        try:
            app.adapter.stop()
        except Exception:
            return
