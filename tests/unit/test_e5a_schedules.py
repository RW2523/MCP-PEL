"""E5a scheduled tasks (ADR-0025): rhythms, and how the scheduler treats owners and refusals."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pel_core.schedules import Rhythm, ScheduleError

T = datetime(2026, 12, 22, 10, 30, tzinfo=UTC)


def test_every_n_minutes_counts_from_the_given_moment() -> None:
    assert Rhythm(every_minutes=15).next_after(T) == datetime(2026, 12, 22, 10, 45, tzinfo=UTC)


def test_daily_runs_at_local_time_today_or_tomorrow() -> None:
    berlin = Rhythm(daily_at="12:00", timezone="Europe/Berlin")  # 11:00 UTC in winter
    assert berlin.next_after(T) == datetime(2026, 12, 22, 11, 0, tzinfo=UTC)
    early = Rhythm(daily_at="08:00", timezone="Europe/Berlin")
    assert early.next_after(T) == datetime(2026, 12, 23, 7, 0, tzinfo=UTC)


def test_daily_follows_daylight_saving_time() -> None:
    spring = datetime(2027, 3, 27, 12, 0, tzinfo=UTC)  # the clocks go forward that night
    rhythm = Rhythm(daily_at="09:00", timezone="Europe/Berlin")
    assert rhythm.next_after(spring) == datetime(2027, 3, 28, 7, 0, tzinfo=UTC)  # CEST


@pytest.mark.parametrize(
    "rhythm",
    [
        Rhythm(),
        Rhythm(every_minutes=15, daily_at="09:00"),
        Rhythm(every_minutes=5),
        Rhythm(every_minutes=7 * 24 * 60 + 1),
        Rhythm(daily_at="25:00"),
        Rhythm(daily_at="09:00", timezone="Mars/Olympus"),
        Rhythm(daily_at="09:00", timezone="../../etc/passwd"),
    ],
)
def test_bad_rhythms_are_refused(rhythm: Rhythm) -> None:
    with pytest.raises(ScheduleError):
        rhythm.check()
