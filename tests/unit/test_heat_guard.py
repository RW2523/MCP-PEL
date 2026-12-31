"""Heat guard: GPU work waits while the Spark is hot and stops before it overheats.

The Spark powered off three times during video generation (2026-12-24/25); the last recording
showed the board going from 64 °C to 94 °C in ten seconds of GPU load. Before the guard,
nothing in MCP-PEL looked at temperature before starting or while running GPU work.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pel_core.gateway.app import _heat_guard
from pel_core.jobs.pools import JOB_CAPABILITIES, load_pools
from pel_core.settings import Settings
from pel_core.system.heat import HeatGuard, read_zone_celsius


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
