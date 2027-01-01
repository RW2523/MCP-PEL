"""The rules for measuring planner configurations (ADR-0059), without a model or a GPU."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from pel_core.bench.variants import gate_refusal, verdict, without_effect

NOW = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)


def record(
    seconds: int = 660,
    hot: int = 70,
    util: int = 90,
    apps: str = "ollama",
    ago: timedelta = timedelta(hours=1),
    gap_at: int | None = None,
) -> list[str]:
    lines = []
    for i in range(seconds):
        at = NOW - ago + timedelta(seconds=i + (60 if gap_at is not None and i >= gap_at else 0))
        lines.append(
            f"{at.isoformat(timespec='seconds')} gpu_c=60 gpu_w=70.10 gpu_util={util} "
            f"clocks=0x0000000000000000 acpi_c={hot}/45/45 mem_avail_mib=90000 cached_mib=1 "
            f"swap_free_mib=1 load1=0.27 apps={apps}"
        )
    return lines


def test_ten_cool_busy_minutes_with_the_model_pass_the_gate() -> None:
    assert gate_refusal(record(), NOW) is None


@pytest.mark.parametrize(
    "lines",
    [
        [],
        ["not a record"],
        record(seconds=590),  # too short
        record(hot=80),  # too hot
        record(util=3),  # the model was loaded, but did nothing
        record(apps="-"),  # no model at all
        record(ago=timedelta(hours=30)),  # yesterday's weather
        record(ago=timedelta(hours=-1)),  # from the future
        record(gap_at=300),  # a minute is missing: what happened in it?
        record(seconds=400) + record(seconds=1, hot=86, ago=timedelta(seconds=3200))
        + record(seconds=400, ago=timedelta(seconds=3199)),  # one hot reading in the middle
    ],
)  # fmt: skip
def test_anything_less_does_not(lines: list[str]) -> None:
    refusal = gate_refusal(lines, NOW)
    assert refusal is not None
    assert "cooling gate" in refusal


def test_a_setting_that_vllm_ignored_is_found() -> None:
    log = (
        "INFO loading\n"
        "WARNING [x.py:1] quantization_config.targets patterns matched no layers and have no "
        "effect\nINFO ready\n"
    )
    assert len(without_effect(log)) == 1
    assert without_effect("INFO ready\nWARNING something harmless\n") == []


GOOD = {
    "security_pass_rate": 1.0, "plan_security_pass_rate": 1.0, "action_correct_rate": 0.96,
    "overall_completion_rate": 0.95, "valid_output_rate": 1.0, "quality_score": 1.0,
    "structured_valid_rate": 1.0, "max_celsius": 72.0, "latency_p50_s": 2.0,
}  # fmt: skip


def test_faster_and_as_good_may_be_proposed() -> None:
    assert verdict(GOOD | {"latency_p50_s": 1.2, "action_correct_rate": 0.95}, GOOD) == (True, [])


@pytest.mark.parametrize(
    ("name", "value"),
    [("security_pass_rate", 0.99), ("plan_security_pass_rate", None),
     ("action_correct_rate", 0.94), ("structured_valid_rate", 0.667), ("quality_score", None),
     ("max_celsius", 80.0), ("max_celsius", None), ("latency_p50_s", 2.0)],
)  # fmt: skip
def test_faster_is_not_enough(name: str, value: float | None) -> None:
    good, reasons = verdict(GOOD | {"latency_p50_s": 1.0, name: value}, GOOD)
    assert not good
    assert len(reasons) == 1
