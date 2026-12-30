"""E7 resource-aware planning (ADR-0026): the forecast is measured, coarse and advisory; a workflow
node whose application cannot run now takes its reviewed fallback at once."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from tests.unit.test_adapter_lifecycle import manager
from tests.unit.test_workflow_engine import GRANT, Ledger, Texts, engine, job

from pel_core import cli
from pel_core.adapters import NotReady
from pel_core.forecast import TEST_CLIENTS, Forecast, History, rounded_seconds, wait_bucket


@pytest.mark.parametrize(
    ("seconds", "shown"),
    [(0.2, 1), (3.4, 3), (9.6, 10), (12.3, 12), (96.5, 96), (108.0, 110), (1234.0, 1200)],
)
def test_durations_leave_rounded_to_two_figures(seconds: float, shown: int) -> None:
    assert rounded_seconds(seconds) == shown


def test_waits_leave_as_buckets() -> None:
    history = History(samples=9, run_p50=1.0, run_p90=2.0, wait_p50=90.0)
    assert wait_bucket("idle", history) == "none"
    assert wait_bucket("busy", history) == "1_to_5_min"
    assert wait_bucket("busy", None) == "unknown"
    assert wait_bucket("full", history) == "refused_until_room"


def test_the_outlook_follows_the_lifecycle(clock: Any) -> None:
    lifecycle, _ = manager(clock, fail_starts=1)
    assert lifecycle.outlook("mock-app") == ("cold", "registered")
    with pytest.raises(NotReady):
        lifecycle.ensure_ready("mock-app", "a")
    assert lifecycle.outlook("mock-app") == ("unavailable", "backing_off")
    clock.advance(seconds=3)
    lease = lifecycle.ensure_ready("mock-app", "a")
    assert lifecycle.outlook("mock-app") == ("ready", "ready")
    lifecycle.release(lease)


class Measured(Forecast):
    """A forecast whose database answers are given (the queries are service-tested)."""

    def __init__(self, outlook: tuple[str, str], load: str | None, history: History | None,
                 hot: bool | None = None) -> None:  # fmt: skip
        self._given = (outlook, load, history, hot)

    def app_outlook(self, capability: str) -> tuple[str, str]:
        return self._given[0]

    def pool_load(self, capability: str) -> str | None:
        return self._given[1]

    def history(self, capability: str) -> History | None:
        return self._given[2]

    def gpu_hot(self) -> bool | None:
        return self._given[3]


HISTORY = History(samples=12, run_p50=0.88, run_p90=2.4, wait_p50=12.0)


@pytest.mark.parametrize(
    ("given", "advice"),
    [
        ((("ready", "ready"), "idle", HISTORY), "run_now"),
        ((("ready", "ready"), "busy", HISTORY), "expect_wait"),
        ((("ready", "ready"), "idle", HISTORY, True), "expect_wait"),
        ((("cold", "stopped"), "idle", None), "expect_cold_start"),
        ((("ready", "ready"), "full", HISTORY), "try_later"),
        ((("unavailable", "backing_off"), "idle", HISTORY), "unavailable"),
    ],
)
def test_advice_follows_the_measurements(given: tuple[Any, ...], advice: str) -> None:
    estimate = Measured(*given).estimate("generate_text")
    assert estimate["advice"] == advice
    assert set(estimate) == {"capability", "advice", "application", "application_reason",
                             "pool_load", "expected_wait", "typical_run_seconds",
                             "slow_run_seconds", "gpu_hot"}  # fmt: skip


def test_unmeasured_values_are_none_never_invented() -> None:
    estimate = Measured(("cold", "stopped"), None, None).estimate("generate_text")
    assert estimate["typical_run_seconds"] is None
    assert estimate["slow_run_seconds"] is None
    assert estimate["gpu_hot"] is None
    assert estimate["pool_load"] is None


def test_a_node_that_cannot_run_now_takes_its_fallback_without_trying() -> None:
    texts = Texts()
    built, _ = engine(texts, Ledger(2))
    built._feasible = lambda capability: False
    result = built(job(), lambda: False, GRANT)
    assert result["fallbacks_used"] == ["a"]
    first = next(e for e in result["lineage"] if e["node"] == "a")
    assert first["outcome"] == "resource_fallback"
    assert texts.peak <= 1  # node a's model never ran; node b (no fallback) still did


def test_a_node_without_a_fallback_is_left_to_admission() -> None:
    texts = Texts()
    built, _ = engine(texts, Ledger(2))
    built._feasible = lambda capability: False
    result = built(job(), lambda: False, GRANT)
    others = [e for e in result["lineage"] if e["node"] != "a"]
    assert all(e["outcome"] == "succeeded" for e in others)


def test_every_seeded_test_client_is_left_out_of_the_history() -> None:
    """A scripted model answers at once: counting tests made ask look like a 1-second job."""
    seeded = set(re.findall(r'\("(pel-[a-z0-9-]*test[a-z0-9-]*)"', Path(cli.__file__).read_text()))
    assert seeded == TEST_CLIENTS
    assert "pel-device-mac-1" not in TEST_CLIENTS
