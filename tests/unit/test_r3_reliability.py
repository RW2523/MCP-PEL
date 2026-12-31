"""Remediation of 2026-12-31, reliability findings, offline. Each fails on the code at bd6dcab.

L1 cancelling a job during a heat pause left the GPU program working for nobody;
L2 one failed pause ended heat pacing for the rest of a video;
L3 stopping a live session while its model loads kept the model leased and the session open;
L4 a failed database write left an application in a state it could not leave;
Q1 a used approval was listed as still approved; Q2 a preview said that a change to a private
   application needs no approval; Q3 an odd response made verify_receipt an internal error.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from tests.unit import test_e4_live_vision as live
from tests.unit import test_f1_self_service as self_service
from tests.unit.test_f1_self_service import AVERAGE, Built, ContextFor, built
from tests.unit.test_heat_guard import Program
from tests.unit.test_workflow_engine import GRANT

from pel_core.adapters.base import AdapterCanceled
from pel_core.adapters.lifecycle import AppState, LifecycleManager, NotReady
from pel_core.adapters.mock import MockAdapter
from pel_core.gateway.preview_tools import APPROVAL_TOOLS
from pel_core.jobs.worker import Canceled
from pel_core.system.heat import HeatGuard
from pel_core.vision.live import LiveFrames, VisionSession

__all__ = ["built"]

# --- L1, L2: heat pacing -----------------------------------------------------------------------


def test_cancelling_during_a_heat_pause_lets_the_program_run_at_once() -> None:
    """Only a running program can be told to drop its work; the confined step has 10 seconds."""
    video = Program(start=80.0, cools=False)
    canceled = threading.Event()
    guard = HeatGuard(read_gpu=lambda: None, read_zones=lambda: 80.0, clock=time.monotonic)

    def wait_until(running: bool) -> bool:
        deadline = time.monotonic() + 2
        while video.running is not running and time.monotonic() < deadline:
            time.sleep(0.005)
        return video.running is running

    with guard.pacing(video.pause, video.resume, canceled.is_set, tick=0.01):
        assert wait_until(running=False)
        canceled.set()
        assert wait_until(running=True)
        assert not wait_until(running=False)  # not paused again while it stops


def test_one_failed_pause_does_not_end_pacing() -> None:
    video = Program()
    failures = iter([True, True])

    def pause() -> bool:
        if next(failures, False):
            video.calls.append(("failed", video.now))
            return False
        return video.pause()

    guard = HeatGuard(read_gpu=lambda: None, read_zones=video.read, clock=lambda: video.now)
    with guard.pacing(pause, video.resume, tick=0.0005):
        limit = time.monotonic() + 2
        while video.now < 200 and time.monotonic() < limit:
            time.sleep(0.0005)
    names = [name for name, _ in video.calls]
    assert names.count("failed") == 2
    assert names.count("pause") > 3
    assert video.hottest <= 82


class Busy(MockAdapter):
    """A program that may still be working after its step was ended."""

    def __init__(self, idle: bool) -> None:
        super().__init__()
        self._idle = idle

    def idle(self) -> bool:
        return self._idle


@pytest.mark.parametrize("idle", [True, False])
def test_a_program_still_working_for_an_ended_job_is_stopped(clock: Any, idle: bool) -> None:
    adapter = Busy(idle)
    lifecycle = LifecycleManager({"mock-app": adapter}, clock)
    lifecycle.release(lifecycle.ensure_ready("mock-app", "job-1"), abandoned=True)
    expected = AppState.READY if idle else AppState.STOPPED
    assert lifecycle.state("mock-app") is expected


def test_a_program_others_use_is_never_stopped_for_one_ended_job(clock: Any) -> None:
    lifecycle = LifecycleManager({"mock-app": Busy(False)}, clock)
    first = lifecycle.ensure_ready("mock-app", "job-1")
    lifecycle.ensure_ready("mock-app", "job-2")
    lifecycle.release(first, abandoned=True)
    assert lifecycle.state("mock-app") is AppState.READY


# --- L3: live vision ---------------------------------------------------------------------------


@pytest.mark.parametrize("failure", [AdapterCanceled(), RuntimeError("load failed")])
def test_a_session_that_ends_while_its_model_loads_leaves_nothing_behind(
    failure: Exception,
) -> None:
    lifecycle = live.Lifecycle()

    def execute(*_: Any, **__: Any) -> Any:
        raise failure

    lifecycle.adapter = lambda app_id: type("A", (), {"execute": staticmethod(execute)})()  # type: ignore[method-assign]
    frames = LiveFrames()
    job = live.session_job()
    with pytest.raises((Canceled, RuntimeError)):
        VisionSession(lifecycle, live.Owners(), frames)(  # type: ignore[arg-type]
            job, lambda: True, GRANT
        )
    assert lifecycle.released == 1
    assert frames.sessions(live.ME) == []


# --- L4: application states --------------------------------------------------------------------


class Store:
    """A state store that is away for the given number of writes of one state."""

    def __init__(self, fail_on: AppState, times: int = 1) -> None:
        self.fail_on, self.times = fail_on, times
        self.written: list[AppState] = []

    def load(self, app_id: str) -> None:
        return None

    def record(self, app_id: str, from_state: Any, to_state: AppState, **_: Any) -> None:
        if to_state is self.fail_on and self.times:
            self.times -= 1
            raise RuntimeError("database away")
        self.written.append(to_state)


def test_nothing_starts_unless_its_start_is_stored(clock: Any) -> None:
    adapter = MockAdapter()
    store = Store(AppState.STARTING)
    lifecycle = LifecycleManager({"mock-app": adapter}, clock, state_store=store)
    with pytest.raises(NotReady, match="state_not_stored"):
        lifecycle.ensure_ready("mock-app", "h")
    assert adapter.start_calls == 0
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h"))  # the database is back
    assert lifecycle.state("mock-app") is AppState.READY


@pytest.mark.parametrize("fail_on", [AppState.STOPPING, AppState.STOPPED, AppState.READY])
def test_a_missed_write_never_keeps_an_application_from_stopping(
    clock: Any, fail_on: AppState
) -> None:
    adapter = MockAdapter()
    store = Store(fail_on)
    lifecycle = LifecycleManager({"mock-app": adapter}, clock, state_store=store)
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h"))
    assert lifecycle.unload("mock-app") == "stopped"
    assert lifecycle.state("mock-app") is AppState.STOPPED
    lifecycle.reap_idle()  # housekeeping writes what was missed, in order
    assert store.written == [AppState.STARTING, AppState.READY, AppState.STOPPING,
                             AppState.STOPPED]  # fmt: skip
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h"))


def test_memory_that_could_not_be_released_is_released_later(clock: Any) -> None:
    from tests.unit.test_adapter_lifecycle import sized_manager

    lifecycle, _, ledger = sized_manager(clock)
    lifecycle.release(lifecycle.ensure_ready("mock-app", "h"))
    real, calls = ledger.release, []

    def flaky(reservation: Any, reason: str = "released") -> None:
        calls.append(reason)
        if len(calls) == 1:
            raise RuntimeError("database away")
        real(reservation, reason)

    ledger.release = flaky  # type: ignore[method-assign]
    assert lifecycle.unload("mock-app") == "stopped"
    assert ledger.released == []
    lifecycle.renew_reservations()
    assert ledger.released == ledger.reserved


def test_housekeeping_does_not_wait_for_an_application_that_is_starting(clock: Any) -> None:
    slow = MockAdapter(start_seconds=3.0)
    lifecycle = LifecycleManager({"mock-app": slow}, clock)
    thread = threading.Thread(target=lifecycle.ensure_ready, args=("mock-app", "h"))
    thread.start()
    time.sleep(0.2)
    began = time.monotonic()
    lifecycle.reap_idle()
    lifecycle.renew_reservations()
    assert time.monotonic() - began < 1
    thread.join()


# --- Q1 to Q3: what the self-service tools say -------------------------------------------------


def test_a_used_single_approval_is_listed_as_used(built: Built, context_for: ContextFor) -> None:
    """Using one sets ``used_at``; ``uses`` counts only the uses of a standing approval."""
    now = datetime.now(UTC)
    who = context_for("analyst")
    row = SimpleNamespace(
        tenant_id=who.tenant_id, user_id=who.user_id, id="apr-" + "1" * 32, action=None,
        workflow="department_brief_reviewed_v1", repository=None, target=None, effect=None,
        api=None, requested_at=now, expires_at=now + timedelta(hours=1), decision="approved",
        decided_at=now, used_at=now, uses=0, max_uses=1,
    )  # fmt: skip
    self_service._sources(built).approvals = [row]
    (shown,) = built.call(who, "list_my_approvals")["approvals"]
    assert (shown["state"], shown["uses"]) == ("used", 1)


def test_a_preview_says_that_a_private_api_may_need_an_approval() -> None:
    assert APPROVAL_TOOLS["invoke_private_api"] == "needed_unless_read"


@pytest.mark.parametrize("change", [
    {"release": "none"}, {"release": None}, {"result": None}, {"status": None},
    {"release": {"receipt_id": "RID"}}, {"result": {"value": 1e400}}, {"result": {"value": 2**70}},
])  # fmt: skip
def test_an_odd_response_is_a_mismatch_and_not_an_internal_error(
    built: Built, context_for: ContextFor, change: dict[str, Any]
) -> None:
    who = context_for("analyst")
    released = built.call(who, "compute_privately", AVERAGE)
    receipt = released["release"]["receipt_id"]
    odd: dict[str, Any] = {**released, **change}
    odd = {k: v for k, v in odd.items() if v is not None}
    text = json.dumps(odd).replace("RID", receipt)
    answer = built.call(who, "verify_receipt", {"receipt_id": receipt, "response_json": text})
    assert answer["valid"] is False
    assert answer["problem"] in ("response_mismatch", "response_names_other_receipt")


def test_a_closing_gateway_waits_for_connections_still_in_use() -> None:
    """Found by the full run: a request that ended just after the gateway closed gave its
    connection back to a pool nobody closes any more, so it stayed open in PostgreSQL."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.pool import QueuePool

    from pel_core.gateway.app import drain

    engine = create_engine("sqlite://", poolclass=QueuePool,
                           connect_args={"check_same_thread": False})  # fmt: skip
    closed: list[bool] = []
    event.listen(engine, "close", lambda *_: closed.append(True))
    borrowed = engine.connect()
    later = threading.Timer(0.2, borrowed.close)
    later.start()
    drain(engine)
    later.join()
    assert closed == [True]
