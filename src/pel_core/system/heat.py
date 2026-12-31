"""Heat guard: GPU work waits while the Spark is hot and stops before it overheats.

Measured on this Spark (2026-12-25, docs/references/KNOWN_ISSUES.md): a 480p video took the
board from 64 °C to 94 °C in ten seconds, and the machine powered off after half a minute at
95 to 98 °C. The guard reads the hottest of the GPU (``nvidia-smi``) and every thermal zone
(``/sys/class/thermal``):

- at ``hold`` °C or more, no new GPU job starts, until everything is below ``cool`` °C again;
- at ``stop`` °C or more, running GPU jobs are stopped and fail as ``overheated``.

- while a video is made, its program is held still from ``pause`` °C until ``pause`` - 10 °C
  (``pacing``, ADR-0053), so that long work finishes instead of being stopped.

It never changes fans, clocks or power; pacing holds MCP-PEL's own program only. A reading that
cannot be made is unavailable, never invented: with no reading at all the guard admits work (as
before it existed) and says so once in the log.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

_logger = logging.getLogger("pel.heat")

DEFAULT_HOLD_C = 80.0
DEFAULT_COOL_C = 75.0
DEFAULT_STOP_C = 90.0
READ_EVERY_SECONDS = 2.0
DEFAULT_PAUSE_C = 70.0
PAUSE_SPAN_C = 10.0
MAX_PAUSE_SECONDS = 20.0
"""Shorter than the 30 s an HTTP request to the held program may wait for its answer."""
PAUSE_TRIES = 5
PAUSE_RETRY_SECONDS = 2.0
"""A pause that fails is tried again after this long, up to ``PAUSE_TRIES`` times in a row."""
RUN_AT_LEAST_SECONDS = 1.0


def read_gpu_celsius() -> float | None:
    """The GPU temperature, through the reviewed read-only ``nvidia-smi`` probe (E1, ADR-0020);
    None when it cannot be read."""
    from pel_core.system.telemetry import SystemProbe

    reading = SystemProbe().gpu().get("temperature.gpu")
    if reading is None or not reading.available or not isinstance(reading.value, int | float):
        return None
    return float(reading.value)


def read_zone_celsius(sys_root: Path = Path("/sys")) -> float | None:
    """The hottest thermal zone; None when there is none."""
    hottest: float | None = None
    for zone in (sys_root / "class/thermal").glob("thermal_zone*"):
        try:
            value = int((zone / "temp").read_text().strip()) / 1000.0
        except (OSError, ValueError):
            continue
        hottest = value if hottest is None else max(hottest, value)
    return hottest


@dataclass
class HeatGuard:
    """Shared by every GPU worker of one gateway; thread-safe."""

    hold: float = DEFAULT_HOLD_C
    cool: float = DEFAULT_COOL_C
    stop: float = DEFAULT_STOP_C
    pause: float = DEFAULT_PAUSE_C
    read_gpu: Callable[[], float | None] = read_gpu_celsius
    read_zones: Callable[[], float | None] = read_zone_celsius
    clock: Callable[[], float] = time.monotonic
    read_every: float = READ_EVERY_SECONDS
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _read_at: float | None = field(default=None, repr=False)
    _hottest: float | None = field(default=None, repr=False)
    _holding: bool = field(default=False, repr=False)
    _said_unavailable: bool = field(default=False, repr=False)

    def __post_init__(self) -> None:
        if not self.cool < self.hold < self.stop:
            raise ValueError("heat guard needs cool < hold < stop")
        if not self.pause < self.stop:
            raise ValueError("heat guard needs pause < stop")

    def hottest(self) -> float | None:
        """The hottest reading now (cached for ``read_every`` seconds)."""
        with self._lock:
            return self._refresh()

    def admits(self) -> bool:
        """May a new GPU job start? False from ``hold`` until everything is below ``cool``."""
        with self._lock:
            celsius = self._refresh()
            if celsius is None:
                return True
            if self._holding and celsius < self.cool:
                self._holding = False
                _logger.warning("heat guard: GPU work resumes (hottest %.0f C)", celsius)
            elif not self._holding and celsius >= self.hold:
                self._holding = True
                _logger.warning("heat guard: new GPU work waits (hottest %.0f C)", celsius)
            return not self._holding

    def must_stop(self) -> bool:
        """Must running GPU work stop now?"""
        with self._lock:
            celsius = self._refresh()
            if celsius is None or celsius < self.stop:
                return False
            self._holding = True  # nothing new starts until it has cooled
            return True

    @contextmanager
    def pacing(self, pause: Callable[[], bool], resume: Callable[[], bool],
               ending: Callable[[], bool] = lambda: False,
               tick: float = 0.25) -> Iterator[None]:  # fmt: skip
        """Hold one program still whenever the board is hot, for as long as this block runs. It
        always runs again afterwards. Without a reading, or when it cannot be paused, nothing is
        held and only ``must_stop`` protects the Spark.

        ``ending`` says that the work is being cancelled: the program then runs again at once and
        is not held any more, because only a running program can be told to drop its work. A pause
        that fails is undone and tried again; after ``PAUSE_TRIES`` failures in a row the program
        cannot be paused (K3s has no pause)."""
        ended = threading.Event()

        def watch() -> None:
            paused_at: float | None = None
            ran_since = float("-inf")
            pauses, held, refused, retry_at = 0, 0.0, 0, float("-inf")
            try:
                while not ended.wait(tick):
                    if ending():
                        return
                    now, celsius = self.clock(), self.read_zones()
                    if paused_at is None:
                        if celsius is None or celsius < self.pause:
                            continue
                        if now - ran_since < RUN_AT_LEAST_SECONDS or now < retry_at:
                            continue
                        paused_at = now  # before asking: a half-done pause is undone as well
                        if not pause():
                            refused += 1
                            if refused >= PAUSE_TRIES:
                                _logger.warning("heat guard: the program cannot be paused")
                                return
                            if resume():
                                paused_at = None
                            retry_at = now + PAUSE_RETRY_SECONDS
                            continue
                        refused = 0
                        pauses += 1
                    elif (
                        celsius is None
                        or celsius <= self.pause - PAUSE_SPAN_C
                        or now - paused_at >= MAX_PAUSE_SECONDS
                    ) and resume():
                        held += now - paused_at
                        paused_at, ran_since = None, now
            finally:
                if paused_at is not None:
                    held += self.clock() - paused_at
                    for _ in range(PAUSE_TRIES):  # never left held still
                        if resume():
                            break
                        time.sleep(tick)
                if pauses:
                    _logger.warning("heat guard: paused %d times, %.0f s in all", pauses, held)

        thread = threading.Thread(target=watch, name="pel-heat-pacing", daemon=True)
        thread.start()
        try:
            yield
        finally:
            ended.set()
            thread.join()

    def _refresh(self) -> float | None:
        now = self.clock()
        if self._read_at is not None and now - self._read_at < self.read_every:
            return self._hottest
        readings = [r for r in (self.read_gpu(), self.read_zones()) if r is not None]
        self._read_at = now
        self._hottest = max(readings) if readings else None
        if self._hottest is None and not self._said_unavailable:
            self._said_unavailable = True
            _logger.warning("heat guard: no temperature reading; GPU work is not held")
        return self._hottest
