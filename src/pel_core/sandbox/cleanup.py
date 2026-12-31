"""Cleanup after a gateway crash (remediation R5).

A confined step runs in its own session and, on the Spark, its own systemd scope, so a gateway
that dies leaves it running; its scratch folder and any job's memory reservation also stay until
they expire. Two things fix this:

- each step asks the kernel to kill it when the gateway thread that started it ends
  (``pel_core.sandbox.parent``), and exits at once if that already happened;
- a gateway that starts while no other one runs ends leftover step processes of this user,
  removes leftover scratch folders in every work folder and releases reservations still held by
  jobs. Beside another gateway it touches nothing: that one's work is never cleaned up
  (``GatewayPresence``). This holds with and without local models: until 2026-12-31 only a gateway
  with models cleaned up, and not every work folder was listed.
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Connection, Engine, text, update

from pel_core.clock import Clock
from pel_core.db.tables import reservations

STEP_MODULES = (
    "pel_core.sandbox.adapter_executor", "pel_core.sandbox.executor", "pel_core.sandbox.compute",
    "pel_core.sandbox.document_extract", "pel_core.sandbox.bridge_step",
    "pel_core.sandbox.speech_step", "pel_core.sandbox.video_step", "pel_core.sandbox.api_step",
)  # fmt: skip
"""Every confined module MCP-PEL starts (``runner.CONFINED_MODULES`` and the agent compute
backend). A test pins this list to those modules."""
_logger = logging.getLogger("pel.cleanup")
WORK_BASE = Path.home() / ".local/share/mcp-pel/work"
WORK_FOLDERS = ("steps", "compute", "extract", "bridge", "video", "speech", "private-api")
"""Every folder under ``WORK_BASE`` in which a confined step gets its scratch folder. A test
compares this list with the folders the code names."""
WORK_PREFIXES = ("job-", "compute-")
"""Scratch folders of confined steps (``runner``) and of the compute backend (``compute``)."""


@dataclass(frozen=True)
class Cleaned:
    processes: int
    folders: int
    reservations: int

    @property
    def anything(self) -> bool:
        return bool(self.processes or self.folders or self.reservations)


def _command(pid: str) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]


def end_leftover_steps(modules: Iterable[str] = STEP_MODULES) -> int:
    """Kill this user's processes running one of MCP-PEL's confined modules (``-m <module>``)."""
    wanted, me, uid, ended = set(modules), os.getpid(), os.getuid(), 0
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
        except OSError:
            continue
        argv = _command(entry.name)
        running = {argv[i + 1] for i, part in enumerate(argv[:-1]) if part == "-m"}
        if running & wanted:
            try:
                os.kill(int(entry.name), signal.SIGKILL)
                ended += 1
            except (ProcessLookupError, PermissionError):
                continue
    return ended


def remove_leftover_folders(roots: Iterable[Path]) -> int:
    """Remove scratch folders (``job-*``, ``compute-*``; never a link) directly inside each work
    root."""
    removed = 0
    for root in roots:
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            if entry.name.startswith(WORK_PREFIXES) and entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
    return removed


def release_job_reservations(engine: Engine, clock: Clock) -> int:
    """Release memory still reserved by jobs: under control, no job of this gateway runs yet,
    so every one of them belonged to a process that is gone."""
    with engine.begin() as db:
        return int(
            db.execute(
                update(reservations)
                .where(reservations.c.holder_kind == "job", reservations.c.released_at.is_(None))
                .values(released_at=clock(), released_reason="released_after_restart")
            ).rowcount
        )


def after_crash(engine: Engine, clock: Clock, work_roots: Iterable[Path]) -> Cleaned:
    """Everything above, in order: processes first, so no step writes into a folder being
    removed. Call only while no other gateway runs."""
    processes = end_leftover_steps()
    return Cleaned(processes, remove_leftover_folders(work_roots),
                   release_job_reservations(engine, clock))  # fmt: skip


_ALONE = text("SELECT pg_try_advisory_lock(hashtextextended('mcp-pel/gateway-running', 9))")
_PRESENT = text("SELECT pg_advisory_lock_shared(hashtextextended('mcp-pel/gateway-running', 9))")
_NOT_ALONE = text("SELECT pg_advisory_unlock(hashtextextended('mcp-pel/gateway-running', 9))")


class GatewayPresence:
    """Says "a gateway runs" to other gateways through a database lock that ends with this
    process, and cleans up after a crashed one when nobody else is there."""

    def __init__(self, engine: Engine, clock: Clock, base: Path = WORK_BASE) -> None:
        self._engine = engine
        self._clock = clock
        self._base = base
        self._held: Connection | None = None

    def enter(self) -> Cleaned | None:
        """Clean up if this is the only gateway, then stay present. None: another one runs."""
        connection = self._engine.connect()
        cleaned = None
        try:
            alone = connection.execute(_ALONE).scalar_one()
            connection.commit()
            if alone:
                roots = [self._base, *(self._base / name for name in WORK_FOLDERS)]
                cleaned = after_crash(self._engine, self._clock, roots)
            connection.execute(_PRESENT)
            if alone:
                connection.execute(_NOT_ALONE)
            connection.commit()
        except BaseException:
            connection.invalidate()  # ends the session, and with it every lock it holds
            connection.close()
            raise
        self._held = connection
        if cleaned is not None and cleaned.anything:
            _logger.warning(
                "cleaned up after a crash: %d step processes, %d folders, %d reservations",
                cleaned.processes, cleaned.folders, cleaned.reservations,
            )  # fmt: skip
        return cleaned

    def leave(self) -> None:
        if self._held is not None:
            self._held.invalidate()
            self._held.close()
            self._held = None
