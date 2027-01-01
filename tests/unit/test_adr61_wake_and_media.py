"""ADR-0061: a stored job wakes a waiting worker; media responses for the viewer and previews."""

from __future__ import annotations

import threading
import time

import pytest
from starlette.requests import Request

from pel_core.jobs.store import JobBell
from pel_core.web.media import media_response


def test_a_ring_wakes_a_waiting_worker_at_once() -> None:
    bell = JobBell()
    woke: list[float] = []

    def wait() -> None:
        started = time.monotonic()
        bell.wait(0, 10.0)
        woke.append(time.monotonic() - started)

    thread = threading.Thread(target=wait)
    thread.start()
    time.sleep(0.05)
    bell.ring()
    thread.join(timeout=5)
    assert woke
    assert woke[0] < 2


def test_a_ring_between_looking_and_waiting_is_not_missed() -> None:
    bell = JobBell()
    heard = bell.rings
    bell.ring()
    started = time.monotonic()
    bell.wait(heard, 10.0)
    assert time.monotonic() - started < 2


def test_without_a_ring_the_worker_looks_again_after_its_pause() -> None:
    bell = JobBell()
    started = time.monotonic()
    bell.wait(bell.rings, 0.05)
    assert time.monotonic() - started >= 0.04


def _ask(wanted: str | None) -> Request:
    headers = [(b"range", wanted.encode())] if wanted else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


@pytest.mark.parametrize(
    ("wanted", "media", "status", "body", "started"),
    [
        (None, "video/mp4", 200, b"0123456789", True),
        ("bytes=0-", "video/mp4", 206, b"0123456789", True),
        ("bytes=0-3", "audio/wav", 206, b"0123", True),
        ("bytes=4-99", "video/mp4", 206, b"456789", False),
        ("bytes=10-", "video/mp4", 416, b"", False),
        ("bytes=-3", "video/mp4", 416, b"", False),
        ("bytes=0-3", "image/png", 200, b"0123456789", True),
    ],
)
def test_ranges_are_served_and_only_the_start_counts_as_a_view(
    wanted: str | None, media: str, status: int, body: bytes, started: bool
) -> None:
    response, first = media_response(_ask(wanted), b"0123456789", media)
    assert (response.status_code, bytes(response.body), first) == (status, body, started)
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
