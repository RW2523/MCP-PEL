"""``propose_meeting_times`` (E5b, ADR-0027): free slots from the owner's calendar, read-only.

The calendar's private ICS link (the owner egress file) is fetched through the egress gateway and
parsed only in the confined sandbox by ``ICS_PARSER``. It returns busy intervals in the requested
window:
- skips events marked TRANSPARENT or CANCELLED;
- expands DAILY and WEEKLY repeats (INTERVAL, COUNT, UNTIL, BYDAY, WKST) and EXDATE, going straight
  to the window however long ago the event began;
- treats other repeat rules as a single occurrence (a limitation, recorded) and says that the
  answer is incomplete.

Where the calendar leaves something open, time is held rather than offered:
- An event without an end or a duration, or with none left between them, takes no time by RFC 5545.
  Something is planned then all the same, so an hour is held (a day for a whole-day event).
- An event in a time zone this computer does not know is held at every time it could mean: between
  the lowest and highest offset the calendar's own VTIMEZONE gives for it, or, without one, from
  UTC+14 to UTC-12, and then the answer is incomplete.
- A busy list cut at ``MAX_BUSY`` is complete up to its last block. Everything after that is busy.

The free slots are then computed here, deterministically, never by a model: working hours,
weekdays, meeting length, at least an hour from now, on the half hour, at most ten.

The calendar belongs to one MCP-PEL user (the owner egress file). Only that user may ask, never
an agent. The result is that person's own data (L2), returned to them over MCP or the viewer;
nothing about it is put in a notification.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, JsonValue

from pel_core.agents.openshell import SandboxCanceled, SandboxError
from pel_core.coding.testrun import WorkspaceSandbox
from pel_core.egress import EgressClient, EgressRefused
from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

PROPOSE_MEETING_TIMES = "propose_meeting_times"
MAX_SLOTS = 10
MAX_BUSY = 250

ICS_PARSER = r"""
import json, re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
UTC = timezone.utc
DAY = timedelta(days=1)
DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
FOLLOWED = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "WKST"}
NONE = timedelta(0)
ANY = (timedelta(hours=-12), timedelta(hours=14))
local = ZoneInfo(inputs["timezone"])
start = datetime.fromisoformat(inputs["start"]).astimezone(UTC)
end = datetime.fromisoformat(inputs["end"]).astimezone(UTC)
raw = open("calendar.ics", "rb").read().decode("utf-8", "replace")
lines = []
for line in raw.replace("\r\n", "\n").split("\n"):
    if line[:1] in (" ", "\t") and lines:
        lines[-1] += line[1:]
    elif line:
        lines.append(line)

def field(line):
    split = re.match(r'((?:[^":]|"[^"]*")*):(.*)', line, re.S)
    head, value = split.groups() if split else (line, "")
    params = re.findall(r';([^=;]+)=("[^"]*"|[^;]*)', head)
    return head.split(";")[0].upper(), {k.upper(): v.strip('"') for k, v in params}, value.strip()

fields = [field(line) for line in lines]
offsets, zone_name, inside = {}, None, False
for name, _, value in fields:
    if value == "VTIMEZONE":
        zone_name, inside = None, name == "BEGIN"
    elif inside and name == "TZID":
        zone_name = value.strip('"')
    elif inside and name in ("TZOFFSETFROM", "TZOFFSETTO") and zone_name:
        s = value[1:].ljust(6, "0")
        gap = timedelta(hours=int(s[:2]), minutes=int(s[2:4]), seconds=int(s[4:6]))
        offsets.setdefault(zone_name, []).append(-gap if value[0] == "-" else gap)

def when(value, params):
    # (moment, whole day, unknown zone's name, its lowest and highest offset from UTC)
    day = date(int(value[:4]), int(value[4:6]), int(value[6:8]))
    if params.get("VALUE") == "DATE" or len(value) == 8:
        return datetime.combine(day, time(0), local), True, None, NONE, NONE
    stamp = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    zone = params.get("TZID")
    if value.endswith("Z") or not zone:
        return stamp.replace(tzinfo=UTC if value[-1] == "Z" else local), False, None, NONE, NONE
    try:
        return stamp.replace(tzinfo=ZoneInfo(zone)), False, None, NONE, NONE
    except Exception:
        known = offsets.get(zone, ANY)
        return stamp.replace(tzinfo=UTC), False, zone, min(known), max(known)

def length(event):
    # (days on the calendar, exact time); an hour or a day where the event gives none
    first, whole, zone, _, high = event["start"]
    days, exact = 0, NONE
    if "end" in event:
        last, _, last_zone, low, _ = event["end"]
        if whole:
            days = (last.date() - first.date()).days
        else:
            exact = last.astimezone(UTC) - first.astimezone(UTC)
            exact += high - low if last_zone != zone else NONE
    elif "duration" in event:
        w, d, h, m, s = (int(n or 0) for n in event["duration"])
        days, exact = 7 * w + d, timedelta(hours=h, minutes=m, seconds=s)
    if days * DAY + exact <= NONE:
        days, exact = (1, NONE) if whole else (0, timedelta(hours=1))
    return days, exact

def repeats(first, whole, high, rule, reach):
    # The rule's own days from ``reach`` before the window to its end, without counting there.
    size = max(1, int(rule.get("INTERVAL", "1")))
    chosen = {DAYS.index(d[-2:]) for d in rule.get("BYDAY", "").split(",") if d[-2:] in DAYS}
    base = first.date()
    if rule["FREQ"] == "WEEKLY":
        opens = rule.get("WKST", "MO")
        opens = DAYS.index(opens) if opens in DAYS else 0
        base -= (base.weekday() - opens) % 7 * DAY
        turns = sorted((d - opens) % 7 for d in chosen or {first.weekday()})
        size *= 7
        dates = lambda i: [base + (i * size + turn) * DAY for turn in turns]
    else:
        def dates(i):
            on = base + i * size * DAY
            return [on] if not chosen or on.weekday() in chosen else []
    until, count = rule.get("UNTIL"), int(rule.get("COUNT", "0"))
    limit = when(until, {})[0] if until else None

    def over(moment):
        if whole or len(until) == 8:  # a whole day's end may be written in UTC
            return moment.date() > limit.date() + (DAY if until[-1] == "Z" else NONE)
        if until[-1] == "Z":
            return moment.astimezone(UTC) - high > limit
        return moment.replace(tzinfo=None) > limit.replace(tzinfo=None)

    i = max(0, ((start - reach).date() - base).days // size)
    made = 0
    if i:  # days repeat after seven turns
        seven = [len(dates(k)) for k in range(7)]
        made = sum(seven) * (i // 7) + sum(seven[: i % 7])
        made -= sum(on < first.date() for on in dates(0))
    last = (end + 2 * DAY).date()
    while base + i * size * DAY <= last:
        for on in dates(i):
            moment = datetime.combine(on, first.time(), first.tzinfo)
            if on < first.date():
                continue
            if (until and over(moment)) or (count and made >= count):
                return
            made += 1
            yield moment
        i += 1

def add(event):
    global complete
    first, whole, zone, low, high = event["start"]
    days, exact = length(event)
    reach = days * DAY + exact + 3 * DAY
    moments, rule = {first}, event.get("rrule")
    opens = first.astimezone(UTC) - high
    if rule and opens < end:
        until = rule.get("UNTIL")
        known = rule.get("FREQ") in ("DAILY", "WEEKLY")
        if not known or set(rule) - FOLLOWED:
            complete = complete and bool(until) and when(until, {})[0] + reach < start
        if known and reach > 1000 * DAY:
            busy.append((max(start, opens), end))
        elif known:
            moments |= set(repeats(first, whole, high, rule, reach))
    for moment in moments:
        at = moment.astimezone(UTC)
        begin, finish = at - high, (moment + days * DAY).astimezone(UTC) + exact - low
        if finish > start and begin < end and (zone, at) not in event["exdates"]:
            busy.append((max(begin, start), min(finish, end)))
            complete = complete and (low, high) != ANY

complete, busy, event, within = True, [], None, 0
for name, params, value in fields:
    if name == "BEGIN" and event is not None:
        within += 1  # an alarm has a DURATION of its own
    elif name == "BEGIN" and value == "VEVENT":
        event = {"exdates": set()}
    elif name == "END" and within:
        within -= 1
    elif name == "END" and event is not None:
        shown = event.get("transp") != "TRANSPARENT" and event.get("status") != "CANCELLED"
        if event.get("start") and shown:
            add(event)
        event = None
    elif event is None or within:
        continue
    elif name in ("DTSTART", "DTEND"):
        event[name[2:].lower()] = when(value, params)
    elif name == "DURATION":
        n = r"(?:(\d{1,6})%s)?"
        form = r"\+?P" + n % "W" + n % "D" + "(?:T" + n % "H" + n % "M" + n % "S" + ")?"
        event["duration"] = re.fullmatch(form, value).groups()
    elif name in ("TRANSP", "STATUS"):
        event[name.lower()] = value.upper()
    elif name == "RRULE":
        given = dict(p.split("=", 1) for p in value.upper().split(";") if "=" in p)
        event["rrule"] = event.get("rrule", {}) | given
    elif name == "RDATE":  # further dates, not followed
        event["rrule"] = event.get("rrule", {}) | {"RDATE": value}
    elif name == "EXDATE":
        for item in value.split(","):
            moment, _, zone, _, _ = when(item, params)
            event["exdates"].add((zone, moment.astimezone(UTC)))
busy.sort()
merged = []
for begin, finish in busy:
    if merged and begin <= merged[-1][1]:
        merged[-1] = (merged[-1][0], max(merged[-1][1], finish))
    else:
        merged.append((begin, finish))
limit = inputs["max_busy"]
pairs = [[b.isoformat(), f.isoformat()] for b, f in merged[:limit]]
result = {"busy": pairs, "truncated": len(merged) > limit, "complete": complete}
"""


class ProposeRequest(Contract):
    duration_minutes: Literal[15, 30, 45, 60, 90, 120] = 30
    days_ahead: Annotated[int, Field(ge=1, le=21)] = 7
    day_start: Annotated[str, Field(pattern=r"^(0[6-9]|1[0-2]):(00|30)$")] = "09:00"
    day_end: Annotated[str, Field(pattern=r"^(1[2-9]|2[0-2]):(00|30)$")] = "17:00"
    timezone: Annotated[str, Field(pattern=r"^[A-Za-z_]+(/[A-Za-z0-9_+-]+)*$", max_length=64)] = (
        "UTC"
    )
    weekdays_only: bool = True


def free_slots(
    busy: list[tuple[datetime, datetime]],
    *,
    now: datetime,
    request: ProposeRequest,
    zone: ZoneInfo,
) -> list[tuple[datetime, datetime]]:
    """Deterministic: the first free starts on the half hour inside working hours, one per free
    block, at most ``MAX_SLOTS``, at least an hour from now."""
    length = timedelta(minutes=request.duration_minutes)
    earliest = now + timedelta(hours=1)
    slots: list[tuple[datetime, datetime]] = []
    first_day = now.astimezone(zone).date()
    for offset in range(request.days_ahead + 1):
        day: date = first_day + timedelta(days=offset)
        if request.weekdays_only and day.weekday() >= 5:
            continue
        opens = datetime.combine(day, time.fromisoformat(request.day_start), zone)
        closes = datetime.combine(day, time.fromisoformat(request.day_end), zone)
        cursor = max(opens, earliest)
        if cursor.minute % 30 or cursor.second or cursor.microsecond:  # up to the next half hour
            cursor = cursor.replace(second=0, microsecond=0)
            cursor += timedelta(minutes=30 - cursor.minute % 30)
        while cursor + length <= closes and len(slots) < MAX_SLOTS:
            clash = next((b for b in busy if b[0] < cursor + length and b[1] > cursor), None)
            if clash is None:
                slots.append((cursor, cursor + length))
                # One proposal per free block: jump past the end of this free stretch.
                nxt = min((b[0] for b in busy if b[0] >= cursor + length), default=closes)
                cursor = max(cursor + length, nxt)
            else:
                cursor = clash[1]
            if cursor.minute % 30 or cursor.second or cursor.microsecond:
                cursor = cursor.replace(second=0, microsecond=0)
                cursor += timedelta(minutes=30 - cursor.minute % 30)
        if len(slots) >= MAX_SLOTS:
            break
    return slots


class MeetingTools:
    def __init__(
        self,
        egress: EgressClient,
        sandbox: WorkspaceSandbox,
        owner: str,
        clock: Callable[[], datetime],
    ) -> None:
        self._egress = egress
        self._sandbox = sandbox
        self._owner = owner
        self._clock = clock

    def propose_meeting_times(self, ctx: TrustedContext, arguments: Any) -> dict[str, JsonValue]:
        request = parse_arguments(ProposeRequest, arguments)
        if ctx.user_id != self._owner or ctx.agent_id is not None:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)  # not yours
        try:
            zone = ZoneInfo(request.timezone)
        except (ZoneInfoNotFoundError, ValueError):
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT) from None
        if request.day_end <= request.day_start:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        now = self._clock()
        window_end = now + timedelta(days=request.days_ahead + 1)
        try:
            reply = self._egress.request("calendar")
        except EgressRefused:
            raise PelError(ErrorCode.BACKEND_UNHEALTHY, ReasonCode.INTERNAL_FAILURE) from None
        if reply.status != 200:
            raise PelError(ErrorCode.BACKEND_UNHEALTHY, ReasonCode.INTERNAL_FAILURE)
        try:
            outcome = self._sandbox.run(
                ICS_PARSER,
                {"start": now.isoformat(), "end": window_end.isoformat(),
                 "timezone": request.timezone, "max_busy": MAX_BUSY},
                timeout_seconds=30, memory_mib=512, files={"calendar.ics": reply.body},
            )  # fmt: skip
        except (SandboxError, SandboxCanceled):
            raise PelError(ErrorCode.BACKEND_UNHEALTHY, ReasonCode.INTERNAL_FAILURE) from None
        busy = _busy(outcome.value if outcome.ok else None)
        if busy is None:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)  # unusable calendar
        whole = isinstance(outcome.value, Mapping) and outcome.value.get("truncated") is False
        held = busy if whole else [*busy, (max((b[1] for b in busy), default=now), window_end)]
        slots = free_slots(held, now=now, request=request, zone=zone)
        return {
            "result": {
                "slots": [
                    {
                        "start": s.astimezone(zone).isoformat(timespec="minutes"),
                        "end": e.astimezone(zone).isoformat(timespec="minutes"),
                    }
                    for s, e in slots
                ],
                "busy_blocks": len(busy),
                "calendar_complete": whole and outcome.value.get("complete") is True,
                "timezone": request.timezone,
                "label": "L2",
            }
        }


def _busy(value: object) -> list[tuple[datetime, datetime]] | None:
    """The sandbox's busy list, re-typed; None if anything is off."""
    if not isinstance(value, Mapping) or not isinstance(value.get("busy"), list):
        return None
    out = []
    if len(value["busy"]) > MAX_BUSY:
        return None
    for pair in value["busy"]:
        if not isinstance(pair, list) or len(pair) != 2:
            return None
        try:
            begin, end = (datetime.fromisoformat(str(p)) for p in pair)
        except ValueError:
            return None
        if begin.tzinfo is None or end.tzinfo is None or end <= begin:
            return None
        out.append((begin.astimezone(UTC), end.astimezone(UTC)))
    return out
