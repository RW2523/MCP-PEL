"""P3.5 lifecycle: one start under concurrency, leases, idle stop, back-off, compatibility."""

from __future__ import annotations

import itertools
import threading
import time
from typing import Any

import pytest

from pel_core.adapters import (
    AppState,
    IllegalAppTransition,
    LifecycleManager,
    NotReady,
    check_app_transition,
)
from pel_core.adapters.keep import CHECK_SECONDS, KeepLoaded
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
    clock.advance(minutes=9)
    with pytest.raises(NotReady, match="failed"):
        lifecycle.ensure_ready("mock-app", "a")
    assert adapter.start_calls == 3  # nothing during the cool-down
    clock.advance(minutes=2)  # R17: one more start after the cool-down, not a crash loop
    with pytest.raises(NotReady, match="failed"):
        lifecycle.ensure_ready("mock-app", "a")
    assert adapter.start_calls == 4
    with pytest.raises(NotReady, match="failed"):
        lifecycle.ensure_ready("mock-app", "a")
    assert adapter.start_calls == 4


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


def test_a_failed_application_recovers_after_its_cool_down(clock: Any) -> None:
    """R17: before the fix a failed application stayed failed until the gateway restarted."""
    lifecycle, _adapter = manager(clock, fail_starts=3)
    for seconds in (0, 2, 4):
        clock.advance(seconds=seconds)
        with pytest.raises(NotReady):
            lifecycle.ensure_ready("mock-app", "a")
    assert lifecycle.state("mock-app") is AppState.FAILED
    clock.advance(minutes=11)
    assert lifecycle.ensure_ready("mock-app", "a").app_id == "mock-app"  # the fourth start works
    assert lifecycle.state("mock-app") is AppState.READY


def test_an_incompatible_application_is_checked_again_later(clock: Any) -> None:
    """R17: fixing the cause (say, restoring a checkpoint) no longer needs a gateway restart."""
    lifecycle, adapter = manager(clock, compatible=False)
    with pytest.raises(NotReady, match="incompatible"):
        lifecycle.ensure_ready("mock-app", "a")
    adapter._compatible = True  # the operator fixed it
    with pytest.raises(NotReady, match="incompatible"):
        lifecycle.ensure_ready("mock-app", "a")  # not re-checked within the minute
    clock.advance(seconds=61)
    assert lifecycle.ensure_ready("mock-app", "a").app_id == "mock-app"
    assert adapter.start_calls == 1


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


# --- audit fixes (2026-12-21) -------------------------------------------------------------


class FakeLedger:
    """Records reservations; ``renew`` fails when told to (the reservation lapsed)."""

    def __init__(self) -> None:
        self.renew_ok = True
        self.reserved: list[str] = []
        self.released: list[str] = []

    def reserve(self, kind: str, holder_id: str, memory_mib: int, ttl: Any) -> Any:
        from pel_core.resources import Reservation

        reservation = Reservation(
            f"rsv-{len(self.reserved):032x}", kind, holder_id, memory_mib, ttl
        )
        self.reserved.append(reservation.id)
        return reservation

    def renew(self, reservation: Any, ttl: Any) -> bool:
        return self.renew_ok

    def release(self, reservation: Any, reason: str = "released") -> None:
        self.released.append(reservation.id)


def sized_manager(clock: Any) -> tuple[LifecycleManager, MockAdapter, FakeLedger]:
    from pel_core.adapters.manifests import load_manifest
    from pel_core.adapters.mock import MANIFEST

    manifest = load_manifest(MANIFEST)
    resources = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = MockAdapter(manifest=manifest.model_copy(update={"resources": resources}))
    ledger = FakeLedger()
    return (
        LifecycleManager({"mock-app": adapter}, clock, ledger),  # type: ignore[arg-type]
        adapter,
        ledger,
    )


def test_an_unhealthy_instance_nobody_holds_is_stopped_and_its_memory_released(
    clock: Any,
) -> None:
    lifecycle, adapter, ledger = sized_manager(clock)
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h"))
    adapter.healthy = False
    adapter._fail_starts = 2  # the restart attempt fails
    with pytest.raises(NotReady):
        lifecycle.ensure_ready("mock-app", "h")
    assert lifecycle.state("mock-app") is AppState.UNHEALTHY
    assert lifecycle.reap_idle() == ["mock-app"]  # no idle wait for an unhealthy instance
    assert lifecycle.state("mock-app") is AppState.STOPPED
    assert ledger.released == ledger.reserved


def test_a_lapsed_reservation_is_taken_again(clock: Any) -> None:
    lifecycle, _, ledger = sized_manager(clock)
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h"))
    ledger.renew_ok = False
    lifecycle.renew_reservations()
    assert len(ledger.reserved) == 2


def test_a_failed_state_write_never_wedges_the_lifecycle(clock: Any) -> None:
    from pel_core.adapters.state_store import StoredApp

    class FlakyStore:
        def __init__(self) -> None:
            self.fail_on = AppState.READY

        def load(self, app_id: str) -> StoredApp | None:
            return None

        def record(self, app_id: str, from_state: Any, to_state: AppState, **_: Any) -> None:
            if to_state is self.fail_on:
                self.fail_on = None  # type: ignore[assignment]
                raise RuntimeError("database unavailable")

    adapter = MockAdapter()
    lifecycle = LifecycleManager({"mock-app": adapter}, clock, state_store=FlakyStore())
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h"))  # it runs: the write is repeated
    assert lifecycle.state("mock-app") is AppState.READY  # memory matches the running instance
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h"))  # no IllegalAppTransition
    assert adapter.start_calls == 1


# --- eviction for memory (P4.4) -----------------------------------------------------------


class TightLedger(FakeLedger):
    """Room for one application at a time."""

    def __init__(self) -> None:
        super().__init__()
        self.held: set[str] = set()

    def reserve(self, kind: str, holder_id: str, memory_mib: int, ttl: Any) -> Any:
        if self.held - {holder_id}:
            return None
        reservation = super().reserve(kind, holder_id, memory_mib, ttl)
        self.held.add(holder_id)
        return reservation

    def release(self, reservation: Any, reason: str = "released") -> None:
        super().release(reservation, reason)
        self.held.discard(reservation.holder_id)


def two_apps(clock: Any) -> tuple[LifecycleManager, MockAdapter, MockAdapter, TightLedger]:
    from pel_core.adapters.manifests import load_manifest
    from pel_core.adapters.mock import MANIFEST

    base = load_manifest(MANIFEST)
    resources = base.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    first = MockAdapter(manifest=base.model_copy(update={"resources": resources}))
    second = MockAdapter(
        manifest=base.model_copy(update={"id": "mock-app-two", "resources": resources})
    )
    ledger = TightLedger()
    lifecycle = LifecycleManager(
        {"mock-app": first, "mock-app-two": second},
        clock,
        ledger,  # type: ignore[arg-type]
    )
    return lifecycle, first, second, ledger


def test_an_idle_application_is_stopped_to_make_room(clock: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr("pel_core.adapters.lifecycle.EVICTION_WAIT_SECONDS", 0.0)
    lifecycle, first, second, _ = two_apps(clock)
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h1"))
    lifecycle.release(lifecycle.ensure_ready("mock-app-two", "h2"))
    assert lifecycle.state("mock-app") is AppState.STOPPED
    assert not first.running
    assert second.running


def test_an_application_in_use_is_never_evicted(clock: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr("pel_core.adapters.lifecycle.EVICTION_WAIT_SECONDS", 0.0)
    lifecycle, first, second, _ = two_apps(clock)
    held = lifecycle.ensure_ready("mock-app", "h1")
    with pytest.raises(NotReady, match="insufficient_resources"):
        lifecycle.ensure_ready("mock-app-two", "h2")
    assert first.running
    assert not second.running
    lifecycle.release(held)


def test_a_failed_application_found_incompatible_keeps_answering_cleanly(clock: Any) -> None:
    """R48 (second audit): after the cool-down a failed app that had become incompatible raised
    IllegalAppTransition (FAILED -> INCOMPATIBLE is not a move) instead of NotReady, every time."""
    lifecycle, adapter = manager(clock, fail_starts=3)
    for seconds in (0, 2, 4):
        clock.advance(seconds=seconds)
        with pytest.raises(NotReady):
            lifecycle.ensure_ready("mock-app", "a")
    assert lifecycle.state("mock-app") is AppState.FAILED
    adapter._compatible = False  # say, a model file was removed meanwhile
    clock.advance(minutes=11)
    for _ in range(2):
        with pytest.raises(NotReady, match="incompatible"):
            lifecycle.ensure_ready("mock-app", "a")
    adapter._compatible = True
    clock.advance(seconds=61)
    assert lifecycle.ensure_ready("mock-app", "a").app_id == "mock-app"


def test_a_job_can_tell_that_its_model_is_still_starting(clock: Any) -> None:
    lifecycle, adapter = manager(clock)
    entered, go = threading.Event(), threading.Event()
    start = adapter.start

    def slow_start() -> None:
        entered.set()
        assert go.wait(10)
        start()

    adapter.start = slow_start  # type: ignore[method-assign]
    threads = [
        threading.Thread(target=lifecycle.ensure_ready, args=("mock-app", job))
        for job in ("job-1", "job-2")
    ]
    threads[0].start()
    assert entered.wait(10)
    threads[1].start()  # waits for the same start
    for _ in range(200):
        if lifecycle.waits_for_start("job-2"):
            break
        time.sleep(0.01)
    assert lifecycle.waits_for_start("job-1")
    assert lifecycle.waits_for_start("job-2")
    assert not lifecycle.waits_for_start("job-3")  # another job learns nothing
    go.set()
    for thread in threads:
        thread.join(timeout=10)
    assert not lifecycle.waits_for_start("job-1")
    assert not lifecycle.waits_for_start("job-2")


def test_a_ready_model_and_a_failed_start_are_not_waiting(clock: Any) -> None:
    lifecycle, adapter = manager(clock, fail_starts=1)
    with pytest.raises(NotReady):
        lifecycle.ensure_ready("mock-app", "job-1")
    assert not lifecycle.waits_for_start("job-1")
    clock.advance(seconds=3)
    lifecycle.release(lifecycle.ensure_ready("mock-app", "job-1"))
    seen: list[bool] = []
    health = adapter.health

    def watched() -> Any:
        seen.append(lifecycle.waits_for_start("job-2"))
        return health()

    adapter.health = watched  # type: ignore[method-assign]
    lifecycle.ensure_ready("mock-app", "job-2")
    assert seen == [False]


# --- the main model stays loaded (ADR-0061) -----------------------------------------------


class KeptAdapter(MockAdapter):
    def __init__(self, **knobs: Any) -> None:
        super().__init__(**knobs)
        self.loads = 0
        self.in_memory = False

    def preload(self, model: str) -> bool:
        if self.in_memory:
            return False
        self.loads += 1
        self.in_memory = True
        return True

    def stop(self) -> None:
        super().stop()
        self.in_memory = False


class Ticks:
    """Time for the keeper: each look is well after the last one."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        self.now += CHECK_SECONDS
        return self.now


def kept(clock: Any, **options: Any) -> tuple[LifecycleManager, KeptAdapter, KeepLoaded]:
    adapter = KeptAdapter()
    lifecycle = LifecycleManager({"mock-app": adapter}, clock)
    keeper = KeepLoaded(lifecycle, "mock-app", "model:1", monotonic=Ticks(), **options)
    return lifecycle, adapter, keeper


def test_a_kept_application_loads_at_once_and_is_never_stopped_for_being_idle(clock: Any) -> None:
    lifecycle, adapter, keeper = kept(clock)
    assert keeper() is True
    assert lifecycle.active_leases("mock-app") == 0
    clock.advance(seconds=86_400)
    assert lifecycle.reap_idle() == []
    assert lifecycle.state("mock-app") is AppState.READY
    assert keeper() is False  # still loaded: nothing is sent again
    assert adapter.loads == 1


def test_a_kept_application_that_died_is_brought_back(clock: Any) -> None:
    lifecycle, adapter, keeper = kept(clock)
    keeper()
    adapter.healthy = adapter.in_memory = False
    assert keeper() is True
    assert lifecycle.state("mock-app") is AppState.READY
    assert (adapter.start_calls, adapter.loads) == (2, 2)


def test_an_operators_unload_lasts_until_a_job_uses_it_again(clock: Any) -> None:
    lifecycle, adapter, keeper = kept(clock)
    keeper()
    assert lifecycle.unload("mock-app") == "stopped"
    assert keeper() is False
    assert lifecycle.state("mock-app") is AppState.STOPPED
    lifecycle.release(lifecycle.ensure_ready("mock-app", "job-1"))
    assert keeper() is True
    assert adapter.loads == 2


def test_nothing_is_loaded_while_hot_or_during_an_emergency_stop(clock: Any) -> None:
    cool = False
    lifecycle, adapter, keeper = kept(clock, admits=lambda: cool)
    assert keeper() is False
    cool = True
    lifecycle.halted = lambda: True
    assert keeper() is False
    assert adapter.start_calls == 0
    lifecycle.halted = lambda: False
    assert keeper() is True


def test_keeping_one_loaded_never_stops_another_but_it_makes_room_itself(
    clock: Any, monkeypatch: Any
) -> None:
    from pel_core.adapters import lifecycle as module

    monkeypatch.setattr(module, "EVICTION_WAIT_SECONDS", 0.0)
    lifecycle, first, second, _ = two_apps(clock)
    names = list(lifecycle._apps)
    lifecycle.release(lifecycle.ensure_ready(names[0], "job-1"))
    with pytest.raises(NotReady, match="insufficient_resources"):
        lifecycle.ensure_ready(names[1], "keep-loaded", evict=False)
    assert first.stop_calls == 0
    lifecycle.keep(names[0])
    lifecycle.release(lifecycle.ensure_ready(names[1], "job-2"))  # a job needs the memory
    assert lifecycle.state(names[0]) is AppState.STOPPED
    assert second.start_calls == 1


def test_only_a_known_application_can_be_kept(clock: Any) -> None:
    with pytest.raises(ValueError, match="unknown"):
        manager(clock)[0].keep("other-app")
