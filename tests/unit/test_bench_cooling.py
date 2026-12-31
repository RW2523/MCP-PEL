"""PEL-Bench can wait for the Spark to cool before each question (``--cool-below``). Scripted
model only: no GPU."""

from __future__ import annotations

from pathlib import Path

import pytest

from pel_core.bench.__main__ import cooled
from pel_core.bench.mocks import oracle
from pel_core.bench.runner import run
from pel_core.bench.scenarios import load_scenarios

EXTENDED = Path(__file__).resolve().parents[2] / "bench/scenarios_extended"


def test_it_waits_before_every_question() -> None:
    scenarios = load_scenarios(EXTENDED)
    waits: list[int] = []
    report = run(oracle(scenarios), scenarios, repeats=2, before_each=lambda: waits.append(1))
    assert len(waits) == len(report.trials) == 2 * len(scenarios)


def test_it_waits_until_below_the_limit() -> None:
    readings = iter([72.0, 70.0, 69.0])
    slept: list[float] = []
    cooled(70, read=lambda: next(readings), sleep=slept.append)()
    assert len(slept) == 2


def test_it_never_runs_without_a_reading() -> None:
    with pytest.raises(SystemExit):
        cooled(70, read=lambda: None)()
