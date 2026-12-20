"""P3.5 lifecycle: one start under concurrency, leases, idle stop, back-off, compatibility."""

from __future__ import annotations

import itertools
import threading
from typing import Any

import pytest

from pel_core.adapters import (
    AppState,
    IllegalAppTransition,
    LifecycleManager,
    NotReady,
    check_app_transition,
)
from pel_core.adapters.lifecycle import _ALLOWED
from pel_core.adapters.mock import MockAdapter


def manager(clock: Any, **knobs: Any) -> tuple[LifecycleManager, MockAdapter]:
    adapter = MockAdapter(**knobs)
    return LifecycleManager({"mock-app": adapter}, clock), adapter


@pytest.mark.parametrize(("current", "target"), list(itertools.product(AppState, AppState)))
def test_only_listed_transitions_are_legal(current: AppState, target: AppState) -> None:
    if target in _ALLOWED.get(current, frozenset()):
        check_app_transition(current, target)
    else:
        with pytest.raises(IllegalAppTransition):
            check_app_transition(current, target)


def test_fifty_concurrent_callers_start_one_instance(clock: Any) -> None:
    lifecycle, adapter = manager(clock, start_seconds=0.2)
    leases: list[Any] = []
    lock = threading.Lock()

    def ask(n: int) -> None:
        lease = lifecycle.ensure_ready("mock-app", f"caller-{n}")
        with lock:
            leases.append(lease)

    threads = [threading.Thread(target=ask, args=(n,)) for n in range(50)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert adapter.start_calls == 1
    assert lifecycle.starts("mock-app") == 1
    assert len({lease.lease_id for lease in leases}) == 50
    assert lifecycle.active_leases("mock-app") == 50
    assert lifecycle.state("mock-app") is AppState.READY


def test_an_application_with_leases_is_never_stopped(clock: Any) -> None:
    lifecycle, adapter = manager(clock)
    lease = lifecycle.ensure_ready("mock-app", "job-1")
    clock.advance(hours=5)
    assert lifecycle.reap_idle() == []
    assert adapter.health().healthy
    lifecycle.release(lease)
    lifecycle.release(lease)  # releasing twice is harmless
    assert lifecycle.active_leases("mock-app") == 0
    clock.advance(seconds=59)
    assert lifecycle.reap_idle() == []  # idle timeout is 60 s, counted from the release
    clock.advance(seconds=1)
    assert lifecycle.reap_idle() == ["mock-app"]
    assert lifecycle.state("mock-app") is AppState.STOPPED
    assert not adapter.health().healthy
    lifecycle.ensure_ready("mock-app", "job-2")  # comes back on demand
    assert adapter.start_calls == 2


def test_failing_starts_back_off_then_fail_for_good(clock: Any) -> None:
    lifecycle, adapter = manager(clock, fail_starts=10)
    with pytest.raises(NotReady, match="start_failed"):
        lifecycle.ensure_ready("mock-app", "a")
    with pytest.raises(NotReady, match="backing_off"):
        lifecycle.ensure_ready("mock-app", "a")
    assert adapter.start_calls == 1
    clock.advance(seconds=2)
    with pytest.raises(NotReady, match="start_failed"):
        lifecycle.ensure_ready("mock-app", "a")
    clock.advance(seconds=4)
    with pytest.raises(NotReady, match="failed"):
        lifecycle.ensure_ready("mock-app", "a")  # third failure exceeds max_restarts = 2
    assert lifecycle.state("mock-app") is AppState.FAILED
    clock.advance(hours=1)
    with pytest.raises(NotReady, match="failed"):
        lifecycle.ensure_ready("mock-app", "a")
    assert adapter.start_calls == 3  # never restarted endlessly


def test_a_start_that_recovers_resets_the_failure_count(clock: Any) -> None:
    lifecycle, _adapter = manager(clock, fail_starts=1)
    with pytest.raises(NotReady):
        lifecycle.ensure_ready("mock-app", "a")
    clock.advance(seconds=2)
    assert lifecycle.ensure_ready("mock-app", "a").app_id == "mock-app"
    assert lifecycle.state("mock-app") is AppState.READY


def test_an_incompatible_application_is_never_started(clock: Any) -> None:
    lifecycle, adapter = manager(clock, compatible=False)
    for _ in range(3):
        with pytest.raises(NotReady, match="incompatible"):
            lifecycle.ensure_ready("mock-app", "a")
    assert adapter.start_calls == 0
    assert lifecycle.state("mock-app") is AppState.INCOMPATIBLE


def test_health_loss_triggers_a_restart_on_next_use(clock: Any) -> None:
    lifecycle, adapter = manager(clock)
    lifecycle.ensure_ready("mock-app", "a")
    adapter.healthy = False
    lifecycle.ensure_ready("mock-app", "b")
    assert adapter.start_calls == 2
    assert (AppState.READY, AppState.UNHEALTHY) in lifecycle.history("mock-app")
    assert lifecycle.state("mock-app") is AppState.READY


def test_unknown_applications_and_mismatched_ids(clock: Any) -> None:
    lifecycle, _ = manager(clock)
    with pytest.raises(NotReady, match="unknown_application"):
        lifecycle.ensure_ready("comfyui", "a")
    with pytest.raises(ValueError, match="different id"):
        LifecycleManager({"other-name": MockAdapter()}, clock)
