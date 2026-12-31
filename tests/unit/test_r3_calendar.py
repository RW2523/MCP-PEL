"""The calendar reader never offers a time over an event it read wrongly or could not place.

Before, it ignored DURATION, counted "every second week" from the event's own weekday, lost a daily
event after about five and a half years, read an unknown time zone as the asker's own, and a busy
list cut at its limit looked like a free calendar afterwards.
"""

from __future__ import annotations

import platform
from collections.abc import Mapping
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from pel_core.agents.openshell import MAX_CODE_BYTES
from pel_core.meetings import ICS_PARSER, MAX_BUSY, MeetingTools
from pel_core.registry.egress_tools import PROPOSE_MEETING_TIMES
from pel_core.sandbox.compute import ConfinedSandbox
from pel_core.sandbox.confine import landlock_abi

BERLIN = ZoneInfo("Europe/Berlin")
NOW = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)  # a Monday
Block = tuple[datetime, datetime]
OUTLOOK_ZONE = """BEGIN:VTIMEZONE
TZID:W. Europe Standard Time
BEGIN:STANDARD
DTSTART:16010101T030000
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:16010101T020000
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
END:DAYLIGHT
END:VTIMEZONE
"""


def parse(ics: str, start: datetime = NOW, days: int = 14, limit: int = MAX_BUSY) -> dict[str, Any]:
    """The reviewed parser itself, run here on text written in this file."""
    scope: dict[str, Any] = {
        "inputs": {"start": start.isoformat(), "end": (start + timedelta(days=days)).isoformat(),
                   "timezone": "Europe/Berlin", "max_busy": limit},
        "open": lambda *_: SimpleNamespace(read=lambda: f"BEGIN:VCALENDAR\n{ics}END:VCALENDAR\n"
                                           .encode()),
    }  # fmt: skip
    exec(compile(ICS_PARSER, "ics", "exec"), scope)  # noqa: S102 - our own reviewed code
    result: dict[str, Any] = scope["result"]
    return result


def busy(ics: str, start: datetime = NOW, days: int = 14) -> list[Block]:
    return [(datetime.fromisoformat(a), datetime.fromisoformat(b))
            for a, b in parse(ics, start, days)["busy"]]  # fmt: skip


def event(*lines: str) -> str:
    return "\n".join(["BEGIN:VEVENT", *lines, "END:VEVENT", ""])


def at(day: int, hour: int = 0, minute: int = 0, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


# --- how long an event lasts ----------------------------------------------------------------------


@pytest.mark.parametrize(("lines", "hours"), [
    (["DTSTART:20261222T090000Z", "DURATION:PT1H30M"], 1.5),
    (["DTSTART:20261222T090000Z", "DURATION:P1DT2H"], 26),
    (["DTSTART:20261222T090000Z", "DURATION:P1W"], 168),
    (["DTSTART:20261222T090000Z", "DURATION:+PT45M"], 0.75),
    (["DTSTART;VALUE=DATE:20261222", "DURATION:P3D"], 72),
    (["DTSTART;VALUE=DATE:20261222"], 24),
    # RFC 5545: an entry with a start only takes no time. Something is at that time all the
    # same, so an hour is held; so for an end equal to the start, which refused the calendar.
    (["DTSTART:20261222T090000Z"], 1),
    (["DTSTART:20261222T090000Z", "DTEND:20261222T090000Z"], 1),
    (["DTSTART:20261222T090000Z", "DURATION:PT0S"], 1),
    # An alarm inside the event has its own DURATION: not the event's.
    (["DTSTART:20261222T090000Z", "DURATION:PT2H", "BEGIN:VALARM", "TRIGGER:-PT15M",
      "DURATION:PT5M", "REPEAT:2", "END:VALARM"], 2),
])  # fmt: skip
def test_an_event_lasts_as_long_as_it_says(lines: list[str], hours: float) -> None:
    ((begin, end),) = busy(event(*lines))
    assert end - begin == timedelta(hours=hours)
    expected = at(21, 23) if "VALUE=DATE" in lines[0] else at(22, 9)  # midnight in Berlin
    assert begin == expected


# --- repeats --------------------------------------------------------------------------------------


def test_every_second_week_is_counted_from_the_start_of_the_week() -> None:
    """From Wednesday 2 December 2026, Mondays and Wednesdays of every second week: 2, 14, 16, 28
    and 30 December. Counting from the Wednesday gave Monday the 7th and the 21st."""
    rule = ("DTSTART:20261202T100000Z", "DURATION:PT1H")
    found = busy(event(*rule, "RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE"), at(1), 31)
    assert [b.day for b, _ in found] == [2, 14, 16, 28, 30]


def test_the_week_starts_where_the_rule_says() -> None:
    """RFC 5545's own example: Tuesday 5 August 1997, every second week, Tuesday and Sunday."""
    lines = ("DTSTART:19970805T090000Z", "DURATION:PT1H")
    start = datetime(1997, 8, 1, tzinfo=UTC)
    rule = "RRULE:FREQ=WEEKLY;INTERVAL=2;COUNT=4;BYDAY=TU,SU"
    monday = busy(event(*lines, f"{rule};WKST=MO"), start, 60)
    sunday = busy(event(*lines, f"{rule};WKST=SU"), start, 60)
    assert [b.day for b, _ in monday] == [5, 10, 19, 24]
    assert [b.day for b, _ in sunday] == [5, 17, 19, 31]


def test_an_old_daily_event_is_still_there() -> None:
    lines = ("DTSTART;TZID=Europe/Berlin:20100104T090000", "DTEND;TZID=Europe/Berlin:20100104T0930"
             "00", "RRULE:FREQ=DAILY")  # fmt: skip
    found = busy(event(*lines), days=7)
    assert [b.astimezone(BERLIN).strftime("%d %H:%M") for b, _ in found] == [
        f"{day} 09:00" for day in range(21, 28)
    ]


def _slow(first: date, freq: str, interval: int, days: set[int], wkst: int, count: int | None,
          until: date | None, last: date) -> list[date]:  # fmt: skip
    """The same rules, day by day from the very start."""
    found: list[date] = []
    week = first - timedelta(days=(first.weekday() - wkst) % 7)
    day = first
    while day <= last and (until is None or day <= until) and (count is None or len(found) < count):
        if freq == "DAILY":
            hit = (day - first).days % interval == 0 and (not days or day.weekday() in days)
        else:
            weeks = (day - week).days // 7
            hit = weeks % interval == 0 and day.weekday() in (days or {first.weekday()})
        if hit:
            found.append(day)
        day += timedelta(days=1)
    return found


def test_the_jump_to_the_window_agrees_with_counting_from_the_start() -> None:
    names = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
    firsts = (date(2026, 12, 23), date(2026, 11, 29), date(2024, 2, 29), date(2017, 5, 6))
    window = {(NOW + timedelta(days=i)).date() for i in range(14)}
    hits = 0
    for first in firsts:
        for freq in ("DAILY", "WEEKLY"):
            for interval in (1, 2, 3, 5):
                for days in (set(), {0, 2}, {6}, {0, 1, 2, 3, 4}):
                    for wkst in (0, 6):
                        total = len(_slow(first, freq, interval, days, wkst, None, None,
                                          date(2026, 12, 27)))  # fmt: skip
                        ends: tuple[tuple[int | None, date | None], ...] = (
                            (None, None), (max(1, total), None), (None, date(2026, 12, 28)),
                        )  # fmt: skip
                        for count, until in ends:
                            rule = f"RRULE:FREQ={freq};INTERVAL={interval};WKST={names[wkst]}"
                            rule += ";BYDAY=" + ",".join(names[d] for d in days) if days else ""
                            rule += f";COUNT={count}" if count else ""
                            rule += f";UNTIL={until:%Y%m%d}T120000Z" if until else ""
                            lines = (f"DTSTART:{first:%Y%m%d}T120000Z", "DURATION:PT1H", rule)
                            expected = set(_slow(first, freq, interval, days, wkst, count, until,
                                                 date(2027, 1, 3)))  # fmt: skip
                            found = {b.date() for b, _ in busy(event(*lines))}
                            # The event's own start is always held, whatever its rule says.
                            assert found == (expected | {first}) & window, lines
                            hits += len(found)
    assert hits > 1000


def test_until_a_date_includes_that_day() -> None:
    lines = ("DTSTART:20261201T100000Z", "DURATION:PT1H", "RRULE:FREQ=DAILY;UNTIL=20261223")
    assert [b.day for b, _ in busy(event(*lines))] == [21, 22, 23]


def test_a_repeat_it_cannot_follow_makes_the_answer_incomplete() -> None:
    lines = ("DTSTART:20260105T100000Z", "DURATION:PT1H")
    assert parse(event(*lines, "RRULE:FREQ=WEEKLY;BYDAY=MO"))["complete"] is True
    assert parse(event(*lines, "RRULE:FREQ=MONTHLY;BYDAY=1MO"))["complete"] is False
    assert parse(event(*lines, "RRULE:FREQ=DAILY;BYHOUR=9,15"))["complete"] is False
    over = parse(event(*lines, "RRULE:FREQ=MONTHLY;UNTIL=20260601T100000Z"))
    assert over["complete"] is True  # it ended long before the window


def test_an_endless_overlap_is_busy_throughout_and_quick() -> None:
    lines = ("DTSTART:19000101T000000Z", "DURATION:P40000D", "RRULE:FREQ=DAILY")
    began = datetime.now(UTC)
    assert busy(event(*lines)) == [(NOW, NOW + timedelta(days=14))]
    assert datetime.now(UTC) - began < timedelta(seconds=5)


# --- unknown time zones ---------------------------------------------------------------------------


def test_an_unknown_zone_holds_every_time_it_could_mean() -> None:
    lines = ("DTSTART;TZID=Office Time:20261222T100000", "DTEND;TZID=Office Time:20261222T110000")
    found = parse(event(*lines))
    ((begin, end),) = busy(event(*lines))
    assert begin <= at(21, 20)  # 10:00 at UTC+14
    assert end >= at(22, 23)  # 11:00 at UTC-12
    assert found["complete"] is False


def test_a_zone_the_calendar_defines_is_placed_within_its_own_offsets() -> None:
    """Outlook writes its own zone names: 10:00 in Berlin, whoever asks and from wherever."""
    zone = '"W. Europe Standard Time"'
    lines = (f"DTSTART;TZID={zone}:20261222T100000", f"DTEND;TZID={zone}:20261222T110000")
    text = OUTLOOK_ZONE + event(*lines)
    assert busy(text) == [(at(22, 8), at(22, 10))]  # 09:00 to 10:00 UTC, an hour for summer time
    assert parse(text)["complete"] is True
    colon = event('DTSTART;TZID="(UTC+01:00) Berlin":20261222T100000', "DURATION:PT1H")
    assert parse(colon)["complete"] is False  # a colon inside quotes is part of the name


def test_an_exception_removes_only_a_time_it_can_be_matched_with() -> None:
    lines = ("DTSTART;TZID=X:20261222T100000", "DURATION:PT1H", "RRULE:FREQ=DAILY;COUNT=2")
    assert len(busy(event(*lines, "EXDATE;TZID=X:20261222T100000,20261223T100000"))) == 0
    known = ("DTSTART:20261222T100000Z", "DURATION:PT1H")
    assert len(busy(event(*known, "EXDATE;TZID=X:20261222T100000"))) == 1  # another 10:00


# --- the tool: a cut list never becomes free time -------------------------------------------------


class _Sandbox:
    def __init__(self, value: Any) -> None:
        self.value = value

    def run(self, code: str, inputs: Mapping[str, Any], **_: Any) -> Any:
        return SimpleNamespace(ok=True, value=self.value)


def propose(sandbox: Any, body: bytes = b"") -> dict[str, Any]:
    egress = SimpleNamespace(request=lambda _: SimpleNamespace(status=200, body=body))
    tools = MeetingTools(egress, sandbox, "owner", lambda: NOW)  # type: ignore[arg-type]
    ctx: Any = SimpleNamespace(user_id="owner", agent_id=None)
    asked = {"timezone": "UTC", "days_ahead": 7, "weekdays_only": False}
    result: Any = tools.propose_meeting_times(ctx, asked)["result"]
    return dict(result)


def test_no_time_is_offered_after_a_cut_busy_list() -> None:
    pairs = [[at(21, 9).isoformat(), at(21, 10).isoformat()],
             [at(22, 9).isoformat(), at(22, 12).isoformat()]]  # fmt: skip
    whole = propose(_Sandbox({"busy": pairs, "truncated": False, "complete": True}))
    assert max(datetime.fromisoformat(s["end"]) for s in whole["slots"]) > at(24)
    cut = propose(_Sandbox({"busy": pairs, "truncated": True, "complete": True}))
    assert cut["slots"]  # before the cut the list is whole
    assert all(datetime.fromisoformat(s["end"]) <= at(22, 12) for s in cut["slots"])
    empty = propose(_Sandbox({"busy": [], "truncated": True, "complete": True}))
    assert empty["slots"] == []
    assert (cut["calendar_complete"], cut["busy_blocks"]) == (False, 2)
    assert whole["calendar_complete"] is True


@pytest.mark.parametrize("value", [{"busy": [], "truncated": False}, {"busy": []}])
def test_an_answer_that_does_not_say_it_is_whole_is_not_called_whole(value: Any) -> None:
    assert propose(_Sandbox(value))["calendar_complete"] is False


def test_the_result_follows_its_declared_schema() -> None:
    from jsonschema import Draft202012Validator

    result = propose(_Sandbox({"busy": [], "truncated": False, "complete": True}))
    schema = PROPOSE_MEETING_TIMES.output_schema
    assert schema is not None
    Draft202012Validator(dict(schema)).validate({"result": result})


@pytest.mark.skipif(
    platform.machine() != "aarch64" or platform.system() != "Linux" or landlock_abi() < 6,
    reason="the confined sandbox runs on Linux aarch64 with Landlock ABI >= 6 only",
)
def test_a_crowded_calendar_through_the_real_sandbox(tmp_path: Path) -> None:
    """300 separate blocks on the first days, then a meeting on day six that no list holds."""
    starts = [NOW + timedelta(minutes=20 * i) for i in range(300)]
    crowded = "".join(
        event(f"DTSTART:{s:%Y%m%dT%H%M%SZ}", f"DTEND:{s + timedelta(minutes=10):%Y%m%dT%H%M%SZ}")
        for s in starts
    )
    late = event("DTSTART:20261226T090000Z", "DTEND:20261226T170000Z")
    sandbox = ConfinedSandbox(tmp_path)
    found = propose(sandbox, f"BEGIN:VCALENDAR\n{crowded}{late}END:VCALENDAR\n".encode())
    assert found["busy_blocks"] == MAX_BUSY
    six = datetime.combine(date(2026, 12, 26), time(0), UTC)
    assert not [s for s in found["slots"] if datetime.fromisoformat(s["end"]) > six]
    assert found["calendar_complete"] is False
    assert len(ICS_PARSER.encode()) <= MAX_CODE_BYTES
