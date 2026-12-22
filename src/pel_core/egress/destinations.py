"""Egress destinations (E5b, ADR-0027): the reviewed public list and the owner's private ones.

Public destinations (news feeds, the Telegram Bot API) are a reviewed file in the repository. The
owner's private destinations are an owner-only file outside Git, ``~/.config/mcp-pel/egress.toml``:
- the Telegram chat that may receive messages: the owner's own, and the only one;
- the calendar's private ICS link, which embeds a secret.

The Telegram bot token is a separate owner-only secret file. Every destination is HTTPS on port
443, with a host and a path prefix; nothing else is reachable.
"""

from __future__ import annotations

import re
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

Kind = Literal["feed", "telegram", "calendar"]
KINDS: dict[str, tuple[int, tuple[str, ...]]] = {
    "feed": (2 * 1024 * 1024, ("application/rss+xml", "application/atom+xml",
                               "application/xml", "text/xml", "text/plain")),
    "telegram": (64 * 1024, ("application/json",)),
    "calendar": (1024 * 1024, ("text/calendar", "text/plain", "application/octet-stream")),
}  # fmt: skip
"""Per kind: the most bytes a response may have, and the content types it may have."""
_ID = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
_USER = re.compile(r"^[a-z][a-z0-9-]{1,62}$")
_HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class DestinationError(ValueError):
    pass


@dataclass(frozen=True)
class Destination:
    id: str
    kind: Kind
    host: str
    path: str
    """The exact path (feeds, calendar) or the prefix (Telegram) a request may use."""
    max_bytes: int
    content_types: tuple[str, ...]
    description: str = ""
    query: str = ""
    """The calendar link's query, if any (part of its secret); never logged."""


def parse_url(destination_id: str, kind: Kind, url: str, description: str = "") -> Destination:
    if not _ID.match(destination_id):
        raise DestinationError("destination ids are short lower-case names")
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.port not in (None, 443) or parts.username or parts.password:
        raise DestinationError(f"{destination_id}: https on port 443 only, without credentials")
    if not _HOST.match(host) or parts.fragment:
        raise DestinationError(f"{destination_id}: a plain DNS name, no fragment")
    if ".." in parts.path or not parts.path.startswith("/"):
        raise DestinationError(f"{destination_id}: a plain absolute path")
    max_bytes, types = KINDS[kind]
    return Destination(destination_id, kind, host, parts.path, max_bytes, types, description,
                       parts.query)  # fmt: skip


def load_destinations(path: Path) -> dict[str, Destination]:
    raw = tomllib.loads(path.read_text())
    if set(raw) - {"id", "version", "destination"}:
        raise DestinationError("unknown fields in the destinations file")
    found: dict[str, Destination] = {}
    for entry in raw.get("destination", []):
        if not isinstance(entry, dict) or set(entry) - {"id", "kind", "url", "description"}:
            raise DestinationError("each destination has id, kind, url and description")
        kind = entry.get("kind")
        if kind not in ("feed", "telegram"):
            raise DestinationError("public destinations are feeds or the Telegram Bot API")
        destination = parse_url(str(entry.get("id")), kind, str(entry.get("url")),
                                str(entry.get("description", ""))[:120])  # fmt: skip
        if destination.id in found:
            raise DestinationError(f"duplicate destination {destination.id}")
        found[destination.id] = destination
    return found


@dataclass(frozen=True)
class OwnerEgress:
    telegram_chat_id: int | None = None
    telegram_user: str | None = None
    """The one MCP-PEL user whose chat this is, and who alone may send to it."""
    calendar: Destination | None = None
    calendar_user: str | None = None
    """The one MCP-PEL user whose calendar this is, and who alone may read its free times."""


def load_owner_egress(path: Path) -> OwnerEgress:
    """The owner's private destinations; empty if the file does not exist."""
    if not path.exists():
        return OwnerEgress()
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise DestinationError("the owner egress file must be a regular file, mode 600")
    raw: dict[str, Any] = tomllib.loads(path.read_text())
    if set(raw) - {"telegram", "calendar"}:
        raise DestinationError("the owner egress file holds [telegram] and [calendar] only")
    telegram, calendar_raw = raw.get("telegram", {}), raw.get("calendar", {})
    if set(telegram) - {"chat_id", "user_id"} or set(calendar_raw) - {"ics_url", "user_id"}:
        raise DestinationError("unknown fields in the owner egress file")
    chat = telegram.get("chat_id")
    if chat is not None and (not isinstance(chat, int) or isinstance(chat, bool) or chat == 0):
        raise DestinationError("telegram.chat_id is your own chat's number")
    ics = calendar_raw.get("ics_url")
    calendar = parse_url("calendar", "calendar", ics) if isinstance(ics, str) else None
    users = {}
    for section, given, needed in (("telegram", telegram, chat is not None),
                                   ("calendar", calendar_raw, calendar is not None)):  # fmt: skip
        user = given.get("user_id")
        if needed and (not isinstance(user, str) or not _USER.match(user)):
            raise DestinationError(f"{section}.user_id names the MCP-PEL user it belongs to")
        users[section] = user if needed else None
    return OwnerEgress(telegram_chat_id=chat, telegram_user=users["telegram"],
                       calendar=calendar, calendar_user=users["calendar"])  # fmt: skip
