"""Text as the model writes it (ADR-0063; owner decision 2027-01-01).

Two small parts, both for plain written answers (``generate_text``) only:

- ``listening`` / ``emit``: how text travels from the adapter to whoever asked for it. The handler
  listens; ``IsolatedAdapter`` passes that on to the confined step, where the adapter emits into
  the step's own output. Nobody listening means nothing is sent, as before.
- ``LiveTexts``: the unfinished texts of this gateway's running jobs, in memory only. They are
  never stored or logged, and are forgotten when the job ends. Reading one goes through
  ``GatewayService.live_text``, which checks the reader each time as for a finished result.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

MAX_LIVE_CHARS = 32_000
"""``generate_text`` refuses a longer answer, so no more than this is ever shown."""

Sink = Callable[[str], None]
_SINK: ContextVar[Sink | None] = ContextVar("pel_live_text", default=None)


@contextmanager
def listening(sink: Sink) -> Iterator[None]:
    token = _SINK.set(sink)
    try:
        yield
    finally:
        _SINK.reset(token)


def listener() -> Sink | None:
    return _SINK.get()


def emit(piece: str) -> None:
    sink = _SINK.get()
    if sink is not None and piece:
        sink(piece)


@dataclass
class _Text:
    parts: list[str] = field(default_factory=list)
    size: int = 0
    audited: bool = False


class LiveTexts:
    def __init__(self) -> None:
        self._texts: dict[str, _Text] = {}
        self._lock = threading.Lock()

    @contextmanager
    def writing(self, job_id: str) -> Iterator[Sink]:
        """A fresh text for this attempt of the job, forgotten when the attempt ends. A late
        piece of an earlier attempt goes to that attempt's own text, never to this one."""
        text = _Text()
        with self._lock:
            self._texts[job_id] = text

        def add(piece: str) -> None:
            with self._lock:
                room = MAX_LIVE_CHARS - text.size
                if room > 0:
                    text.parts.append(piece[:room])
                    text.size += len(text.parts[-1])

        try:
            yield add
        finally:
            with self._lock:
                if self._texts.get(job_id) is text:
                    del self._texts[job_id]

    def read(self, job_id: str) -> str | None:
        """The text so far; None before the first word and when there is none."""
        with self._lock:
            text = self._texts.get(job_id)
            if text is None or not text.parts:
                return None
            if len(text.parts) > 1:
                text.parts = ["".join(text.parts)]
            return text.parts[0]

    def audit_once(self, job_id: str, write: Callable[[], None]) -> None:
        """Run ``write`` before the first words of an attempt leave. If it raises, nothing does,
        and the next reading tries again."""
        with self._lock:
            text = self._texts.get(job_id)
            if text is None or text.audited:
                return
        write()
        text.audited = True
