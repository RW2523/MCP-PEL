"""Heat guard: GPU work waits while the Spark is hot and stops before it overheats.

The Spark powered off three times during video generation (2026-12-24/25); the last recording
showed the board going from 64 °C to 94 °C in ten seconds of GPU load. Before the guard,
nothing in MCP-PEL looked at temperature before starting or while running GPU work.
"""

from __future__ import annotations

import time
from itertools import pairwise
from pathlib import Path

import pytest

from pel_core.gateway.app import _heat_guard
from pel_core.jobs.pools import JOB_CAPABILITIES, load_pools
from pel_core.settings import Settings
from pel_core.system.heat import PAUSE_TRIES, HeatGuard, read_zone_celsius


class Sensors:
    def __init__(self) -> None:
        self.gpu: float | None = 60.0
        self.board: float | None = 60.0
        self.now = 0.0
        self.reads = 0

    def read_gpu(self) -> float | None:
        self.reads += 1
        return self.gpu

    def read_board(self) -> float | None:
        return self.board

    def guard(self) -> HeatGuard:
        return HeatGuard(read_gpu=self.read_gpu, read_zones=self.read_board,
                         clock=lambda: self.now, read_every=0.0)  # fmt: skip


def test_new_gpu_work_waits_from_hold_until_below_cool() -> None:
    sensors = Sensors()
    guard = sensors.guard()
    assert guard.admits()
    sensors.board = 80.0  # the hottest reading counts, board or GPU
    assert not guard.admits()
    sensors.board = 77.0  # cooler, but not yet below 75: still waiting (no flapping)
    assert not guard.admits()
    sensors.board = 74.0
    assert guard.admits()
    sensors.gpu = 82.0
    assert not guard.admits()


def test_running_gpu_work_stops_at_the_stop_temperature_and_nothing_new_starts() -> None:
    sensors = Sensors()
    guard = sensors.guard()
    sensors.board = 89.0
    assert not guard.must_stop()
    sensors.board = 94.0  # ten seconds into the video that froze the Spark
    assert guard.must_stop()
    sensors.board = 78.0
    assert not guard.must_stop()
    assert not guard.admits()  # it held from the stop: waits until below 75
    sensors.board = sensors.gpu = 70.0
    assert guard.admits()


def test_no_reading_is_unavailable_not_invented() -> None:
    sensors = Sensors()
    sensors.gpu = sensors.board = None
    guard = sensors.guard()
    assert guard.hottest() is None
    assert guard.admits()
    assert not guard.must_stop()
    sensors.gpu = 91.0  # one sensor is enough
    assert guard.hottest() == 91.0
    assert guard.must_stop()


def test_readings_are_cached_between_heartbeats() -> None:
    sensors = Sensors()
    guard = HeatGuard(read_gpu=sensors.read_gpu, read_zones=sensors.read_board,
                      clock=lambda: sensors.now, read_every=2.0)  # fmt: skip
    for _ in range(5):
        guard.admits()
        guard.must_stop()
    assert sensors.reads == 1
    sensors.now = 2.5
    guard.admits()
    assert sensors.reads == 2


def test_thresholds_must_be_ordered() -> None:
    with pytest.raises(ValueError, match="cool < hold < stop"):
        HeatGuard(hold=80, cool=85, stop=90)
    with pytest.raises(ValueError, match="cool < hold < stop"):
        HeatGuard(hold=95, cool=75, stop=90)


def test_the_hottest_thermal_zone_is_read(tmp_path: Path) -> None:
    for index, milli in enumerate(("64000", "97000", "not a number")):
        zone = tmp_path / f"class/thermal/thermal_zone{index}"
        zone.mkdir(parents=True)
        (zone / "temp").write_text(milli)
    assert read_zone_celsius(tmp_path) == 97.0
    assert read_zone_celsius(tmp_path / "missing") is None


def test_only_gpu_pools_are_guarded() -> None:
    pools = load_pools(Path("pools/worker_pools_v1.toml"), JOB_CAPABILITIES)
    gpu = {name for name, spec in pools.pools.items() if spec.uses_gpu}
    assert gpu == {"llm", "embeddings", "vision", "ocr", "agent", "analytics"}
    # ADR-0050: speech runs on the processor, which heats the same board.
    assert {n for n, s in pools.pools.items() if s.guarded} - gpu == {"audio", "voice", "video"}


def test_every_job_that_can_call_a_model_is_guarded() -> None:
    """ADR-0049: ``analyze_document`` ran in the CPU pool and ``run_workflow`` in an unguarded
    one, so a scan or a workflow step could load the GPU while everything else was held."""
    pools = load_pools(Path("pools/worker_pools_v1.toml"), JOB_CAPABILITIES)
    without_a_model = {"apply_code_change", "send_agent_notification", "execute_browser_task",
                       "mock_long_task", "invoke_private_api"}  # fmt: skip
    unguarded = {name for name, spec in pools.capabilities.items()
                 if not pools.pools[spec.pool].guarded}  # fmt: skip
    assert unguarded == without_a_model


def test_the_gateway_builds_the_guard_from_settings() -> None:
    on = _heat_guard(Settings(heat_hold_c=78, heat_cool_c=70, heat_stop_c=88))
    assert on is not None
    assert (on.hold, on.cool, on.stop) == (78, 70, 88)
    default = _heat_guard(Settings())
    assert default is not None
    assert (default.hold, default.cool, default.stop) == (80, 75, 90)
    assert _heat_guard(Settings(heat_guard=False)) is None


def test_a_gpu_pool_worker_asks_the_guard_before_each_claim() -> None:
    from pel_core.gateway.app import claim_rule

    sensors = Sensors()
    guard = sensors.guard()
    assert claim_rule(0, None) is None  # a CPU pool with no memory floor: never held
    rule = claim_rule(0, guard)
    assert rule is not None
    assert rule()
    sensors.gpu = 85.0
    assert not rule()
    huge = claim_rule(10_000_000, None)  # E2's memory floor still applies on its own
    assert huge is not None
    assert not huge()


# --- pacing (ADR-0053) -------------------------------------------------------------------


class Program:
    """Heats the board while it runs and lets it cool while it is held still."""

    def __init__(self, start: float = 50.0, *, can_pause: bool = True, cools: bool = True) -> None:
        self.celsius, self.now, self.running = start, 0.0, True
        self.can_pause, self.cools = can_pause, cools
        self.hottest, self.calls = start, [("start", 0.0)]

    def read(self) -> float | None:  # one reading is one second
        self.now += 1.0
        self.celsius += 2.0 if self.running else (-3.0 if self.cools else 0.0)
        self.hottest = max(self.hottest, self.celsius)
        return self.celsius

    def pause(self) -> bool:
        self.calls.append(("pause", self.now))
        self.running = not self.can_pause
        return self.can_pause

    def resume(self) -> bool:
        self.calls.append(("resume", self.now))
        self.running = True
        return True

    def paced(self, seconds: float) -> None:
        guard = HeatGuard(read_gpu=lambda: None, read_zones=self.read, clock=lambda: self.now)
        with guard.pacing(self.pause, self.resume, tick=0.0005):
            limit = time.monotonic() + 1  # nobody reads the clock once pacing has given up
            while self.now < seconds and time.monotonic() < limit:
                time.sleep(0.0005)


def test_long_work_is_paused_often_enough_to_stay_cool() -> None:
    """Without pacing, a real one-second video took the board to 84 C and longer ones froze it."""
    video = Program()
    video.paced(200)
    names = [name for name, _ in video.calls[1:]]
    assert names[:4] == ["pause", "resume", "pause", "resume"]
    assert video.hottest <= 80
    assert video.running


def test_the_program_always_runs_again_and_is_never_held_too_long() -> None:
    stuck = Program(start=70.0, cools=False)  # a hot room: it does not cool
    stuck.paced(100)
    assert stuck.running  # also when the work ends during a pause
    for (name, at), (_, until) in pairwise(stuck.calls[1:]):
        if name == "pause":
            assert until - at <= 22  # below the 30 s its callers wait
        else:
            assert until - at >= 1


def test_a_program_that_cannot_be_paused_is_asked_a_few_times_and_let_run() -> None:
    k3s = Program(can_pause=False)
    k3s.paced(60)
    assert [name for name, _ in k3s.calls[1:]] == ["pause", "resume"] * PAUSE_TRIES
    assert k3s.running
    with pytest.raises(ValueError, match="pause < stop"):
        HeatGuard(pause=90, stop=90)


def test_a_failure_during_a_pause_still_lets_it_run_again() -> None:
    video = Program(start=74.0)
    guard = HeatGuard(read_gpu=lambda: None, read_zones=video.read, clock=lambda: video.now)

    def fail_while_paused() -> None:
        with guard.pacing(video.pause, video.resume, tick=0.0005):
            while video.running:
                time.sleep(0.0005)
            raise RuntimeError

    with pytest.raises(RuntimeError):
        fail_while_paused()
    assert video.running
    assert _heat_guard(Settings(heat_pause_c=70)).pause == 70  # type: ignore[union-attr]


def test_only_our_own_container_is_ever_paused() -> None:
    script = Path("deploy/model-profiles/comfyui.sh").read_text()
    lines = [line.strip() for line in script.splitlines() if "pause " in line and "docker" in line]
    assert lines
    assert all('"$NAME"' in line for line in lines)
    assert "NAME=mcp-pel-comfyui\n" in script


def test_stopping_the_program_ends_a_pause_first() -> None:
    """A gateway that died during a pause leaves it paused; the next one stops it on start."""
    script = Path("deploy/model-profiles/comfyui.sh").read_text()
    stop = script[script.index("\n  stop)") :]
    assert stop.index("docker unpause") < stop.index("docker stop")
