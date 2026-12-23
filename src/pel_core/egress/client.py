"""The egress client (E5b, ADR-0027): the only code in MCP-PEL that connects beyond loopback.

Every request:
1. names a reviewed destination (never a URL from a caller or a model) and, at most, a checked
   path suffix (the Telegram method and token);
2. resolves the host and refuses it if any address is not globally routable: loopback, private,
   link-local, CGNAT and tailnet (100.64/10), multicast, reserved;
3. connects to the address it checked (so DNS cannot be switched between check and connect),
   with TLS to the destination's name and the system's certificate store;
4. follows a redirect only within the same destination (host and path prefix), at most twice;
5. reads at most the destination's byte limit, within ``TIMEOUT_SECONDS``, and checks the
   content type;
6. reports the destination id, method, status, byte counts and time to ``record``. Never the
   path, query, token or body.

There are no cookies, no proxies from the environment, and a fixed User-Agent that says nothing
about the owner.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from pel_core.egress.destinations import Destination

TIMEOUT_SECONDS = 15.0
MAX_REDIRECTS = 2
USER_AGENT = "MCP-PEL/0.1 (private research feed reader)"
_SUFFIX = re.compile(r"^[A-Za-z0-9:_/.-]{0,200}$")

Resolver = Callable[[str], list[str]]
Fetch = Callable[
    [Destination, str, str, str, bytes | None, Mapping[str, str], int],
    tuple[int, Mapping[str, str], bytes],
]
"""(destination, address, method, path with query, body, headers, limit) → (status, headers,
body of at most limit + 1 bytes)."""
Record = Callable[[str, str, int | None, int, int, float], None]


class EgressRefused(Exception):
    """A request MCP-PEL will not make, or a response it will not accept. A fixed reason."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class EgressResponse:
    status: int
    content_type: str
    body: bytes


def resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise EgressRefused("name_unresolved") from None
    return sorted({str(info[4][0]) for info in infos})


def public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(ip.is_global) and not ip.is_multicast


class _Pinned(http.client.HTTPSConnection):
    """HTTPS to the checked address, with TLS for the destination's name."""

    def __init__(self, host: str, address: str, context: ssl.SSLContext) -> None:
        super().__init__(host, 443, timeout=TIMEOUT_SECONDS, context=context)
        self._address = address
        self._tls = context

    def connect(self) -> None:
        sock = socket.create_connection((self._address, 443), TIMEOUT_SECONDS)
        self.sock = self._tls.wrap_socket(sock, server_hostname=self.host)


def https_fetch(
    destination: Destination,
    address: str,
    method: str,
    target: str,
    body: bytes | None,
    headers: Mapping[str, str],
    limit: int,
) -> tuple[int, Mapping[str, str], bytes]:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    connection = _Pinned(destination.host, address, context)
    try:
        connection.request(method, target, body=body, headers=dict(headers))
        response = connection.getresponse()
        data = response.read(limit + 1)
        return response.status, {k.lower(): v for k, v in response.getheaders()}, data
    except (OSError, http.client.HTTPException):
        raise EgressRefused("connection_failed") from None
    finally:
        connection.close()


class EgressClient:
    def __init__(
        self,
        destinations: Mapping[str, Destination],
        *,
        record: Record,
        resolver: Resolver = resolve,
        fetch: Fetch = https_fetch,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._destinations = dict(destinations)
        self._record = record
        self._resolve = resolver
        self._fetch = fetch
        self._monotonic = monotonic

    def has(self, destination_id: str) -> bool:
        return destination_id in self._destinations

    def request(
        self,
        destination_id: str,
        *,
        method: str = "GET",
        suffix: str = "",
        body: bytes | None = None,
        content_type: str | None = None,
    ) -> EgressResponse:
        destination = self._destinations.get(destination_id)
        if destination is None:
            # Audited (and an incident upstream) under a fixed name: never the requested string.
            self._record("unknown", "unknown_destination", None, 0, 0, 0.0)
            raise EgressRefused("unknown_destination")
        if method not in ("GET", "POST") or not _SUFFIX.match(suffix) or ".." in suffix:
            raise EgressRefused("bad_request")
        if suffix and destination.kind != "telegram":
            raise EgressRefused("bad_request")  # feeds and the calendar are exact addresses
        started = self._monotonic()
        status: int | None = None
        received = 0
        try:
            addresses = self._resolve(destination.host)
            if not addresses or not all(public(a) for a in addresses):
                raise EgressRefused("address_refused")
            path = destination.path + suffix
            target = path + (f"?{destination.query}" if destination.query else "")
            headers = {"User-Agent": USER_AGENT, "Accept": ", ".join(destination.content_types),
                       "Connection": "close"}  # fmt: skip
            if body is not None:
                headers["Content-Type"] = content_type or "application/json"
            for _ in range(MAX_REDIRECTS + 1):
                status, reply_headers, data = self._fetch(
                    destination, addresses[0], method, target, body, headers, destination.max_bytes
                )
                received = len(data)
                if 300 <= status < 400:
                    target = self._redirect(destination, reply_headers.get("location", ""))
                    continue
                break
            else:
                raise EgressRefused("too_many_redirects")
            if received > destination.max_bytes:
                raise EgressRefused("too_large")
            kind = reply_headers.get("content-type", "").split(";")[0].strip().lower()
            if status == 200 and kind not in destination.content_types:
                raise EgressRefused("content_type")
            self._record(destination.id, "allowed", status, len(body or b""), received,
                         self._monotonic() - started)  # fmt: skip
            return EgressResponse(status, kind, data)
        except EgressRefused as refused:
            self._record(destination.id, refused.reason, status, len(body or b""), received,
                         self._monotonic() - started)  # fmt: skip
            raise

    @staticmethod
    def _redirect(destination: Destination, location: str) -> str:
        """A redirect within the same destination only (same host, same path or prefix)."""
        parts = urlsplit(location)
        same_host = parts.scheme in ("", "https") and (parts.hostname or destination.host) == (
            destination.host
        )
        if not same_host or ".." in parts.path:
            raise EgressRefused("redirect_refused")
        allowed = (
            parts.path.startswith(destination.path)
            if destination.kind == "telegram"
            else parts.path.rstrip("/") == destination.path.rstrip("/")
        )
        if not allowed:
            raise EgressRefused("redirect_refused")
        return parts.path + (f"?{parts.query}" if parts.query else "")
