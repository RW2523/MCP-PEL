"""Cleanup after a gateway crash (remediation R5).

A confined step runs in its own session and, on the Spark, its own systemd scope, so a gateway
that dies leaves it running; its scratch folder and any job's memory reservation also stay until
they expire. Two things fix this:

- each step asks the kernel to kill it when the gateway thread that started it ends
  (``pel_core.sandbox.parent``), and exits at once if that already happened;
- when a gateway takes control of the applications (only one may, ``claim_control``), it ends
  leftover step processes of this user, removes leftover scratch folders in its work roots and
  releases reservations still held by jobs. Without control it touches nothing: another
  gateway's work is never cleaned up.
"""

from __future__ import annotations

import os
import shutil
import signal
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, update

from pel_core.clock import Clock
from pel_core.db.tables import reservations

STEP_MODULES = (
    "pel_core.sandbox.adapter_executor", "pel_core.sandbox.executor", "pel_core.sandbox.compute",
    "pel_core.sandbox.document_extract", "pel_core.sandbox.bridge_step",
    "pel_core.sandbox.speech_step", "pel_core.sandbox.video_step", "pel_core.sandbox.api_step",
)  # fmt: skip
"""Every confined module MCP-PEL starts (``runner.CONFINED_MODULES`` and the agent compute
backend). A test pins this list to those modules."""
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
    removed. Call only while holding application control."""
    processes = end_leftover_steps()
    return Cleaned(processes, remove_leftover_folders(work_roots),
                   release_job_reservations(engine, clock))  # fmt: skip
