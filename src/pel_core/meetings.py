"""``propose_meeting_times`` (E5b, ADR-0027): free slots from the owner's calendar, read-only.

The calendar's private ICS link (the owner egress file) is fetched through the egress gateway and
parsed only in the confined sandbox by ``ICS_PARSER``. It returns busy intervals in the requested
window:
- skips events marked TRANSPARENT or CANCELLED;
- expands DAILY and WEEKLY repeats (INTERVAL, COUNT, UNTIL, BYDAY) and EXDATE;
- treats other repeat rules as a single occurrence (a limitation, recorded).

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
import json
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
UTC = timezone.utc
local = ZoneInfo(inputs["timezone"])
start = datetime.fromisoformat(inputs["start"])
end = datetime.fromisoformat(inputs["end"])
raw = open("calendar.ics", "rb").read().decode("utf-8", "replace")
lines = []
for line in raw.replace("\r\n", "\n").split("\n"):
    if line[:1] in (" ", "\t") and lines:
        lines[-1] += line[1:]
    elif line:
        lines.append(line)

def when(value, params):
    zone = params.get("TZID")
    if params.get("VALUE") == "DATE" or len(value) == 8:
        day = date(int(value[:4]), int(value[4:6]), int(value[6:8]))
        return datetime.combine(day, time(0), local), True
    stamp = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        return stamp.replace(tzinfo=UTC), False
    try:
        return stamp.replace(tzinfo=ZoneInfo(zone) if zone else local), False
    except Exception:
        return stamp.replace(tzinfo=local), False

def field(line):
    head, _, value = line.partition(":")
    name, *rest = head.split(";")
    params = dict(p.split("=", 1) for p in rest if "=" in p)
    return name.upper(), params, value.strip()

busy = []
event = None
for line in lines:
    name, params, value = field(line)
    if name == "BEGIN" and value == "VEVENT":
        event = {"exdates": set()}
    elif name == "END" and value == "VEVENT" and event is not None:
        shown = event.get("transp") != "TRANSPARENT" and event.get("status") != "CANCELLED"
        if event.get("start") and shown:
            first, all_day = event["start"]
            if event.get("end"):
                length = event["end"][0] - first
            else:
                length = timedelta(days=1) if all_day else timedelta(hours=1)
            occurrences = [first]
            rule = event.get("rrule")
            if rule and rule.get("FREQ") in ("DAILY", "WEEKLY"):
                weekly = rule["FREQ"] == "WEEKLY"
                step = timedelta(days=int(rule.get("INTERVAL", "1")) * (7 if weekly else 1))
                days = rule.get("BYDAY", "")
                names = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
                weekdays = {names.index(d[-2:]) for d in days.split(",") if d[-2:] in names}
                count = int(rule["COUNT"]) if "COUNT" in rule else None
                until = when(rule["UNTIL"], {})[0] if "UNTIL" in rule else None
                occurrences, current, made = [], first, 0
                while current < end and made < 2000:
                    span = 7 if weekly and weekdays else 1
                    week = [current + timedelta(days=i) for i in range(span)]
                    for moment in week:
                        if weekly and weekdays and moment.weekday() not in weekdays:
                            continue
                        late = until and moment > until
                        if moment < first or late or (count is not None and made >= count):
                            continue
                        occurrences.append(moment)
                        made += 1
                    current += step
            for moment in occurrences:
                if moment.astimezone(UTC).replace(microsecond=0) in event["exdates"]:
                    continue
                finish = moment + length
                if finish > start and moment < end:
                    busy.append((max(moment, start), min(finish, end)))
        event = None
    elif event is not None:
        if name == "DTSTART":
            event["start"] = when(value, params)
        elif name == "DTEND":
            event["end"] = when(value, params)
        elif name == "TRANSP":
            event["transp"] = value.upper()
        elif name == "STATUS":
            event["status"] = value.upper()
        elif name == "RRULE":
            event["rrule"] = dict(p.split("=", 1) for p in value.split(";") if "=" in p)
        elif name == "EXDATE":
            for item in value.split(","):
                event["exdates"].add(when(item, params)[0].astimezone(UTC).replace(microsecond=0))
busy.sort()
merged = []
for begin, finish in busy:
    if merged and begin <= merged[-1][1]:
        merged[-1] = (merged[-1][0], max(merged[-1][1], finish))
    else:
        merged.append((begin, finish))
limit = inputs["max_busy"]
pairs = [[b.astimezone(UTC).isoformat(), f.astimezone(UTC).isoformat()] for b, f in merged[:limit]]
result = {"busy": pairs, "truncated": len(merged) > limit}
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
        slots = free_slots(busy, now=now, request=request, zone=zone)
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
                "timezone": request.timezone,
                "label": "L2",
            }
        }


def _busy(value: object) -> list[tuple[datetime, datetime]] | None:
    """The sandbox's busy list, re-typed; None if anything is off."""
    if not isinstance(value, Mapping) or not isinstance(value.get("busy"), list):
        return None
    out = []
    for pair in value["busy"][:MAX_BUSY]:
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
