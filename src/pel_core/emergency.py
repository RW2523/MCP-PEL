"""Emergency stop (F1, ADR-0033).

One machine-wide flag (``pel.emergency_state``, migration 0025). Setting it:

- the job claim and the scheduler read it in their own queries, so nothing new starts from that
  moment, in any gateway process;
- the gateway refuses every tool except ``ALLOWED_DURING_STOP`` (``POLICY_DENIED``,
  ``emergency_stop``);
- the gateway's command runner carries out the ``emergency_stop`` operator command: it cancels
  every unfinished job (running steps get SIGTERM, the grace period, then kill) and stops every
  MCP-PEL model application. Nothing outside MCP-PEL is touched.

It is requested from the console (an operator command) or with ``pelctl emergency-stop``, which
also sets the flag at once. Only the owner lifts it: ``pelctl resume`` (a database trigger refuses
every other role). Cancelled jobs stay cancelled; a schedule that came due during the stop runs
once after it is lifted.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from pel_core.clock import Clock

ALLOWED_DURING_STOP = frozenset({
    "get_system_status", "get_my_permissions", "list_capabilities", "get_job_status",
})  # fmt: skip
"""Read-only answers about the caller that stay available while everything else is stopped."""
CACHE_SECONDS = 1.0
ACTIVE = text("SELECT active FROM pel.emergency_state")
NOT_STOPPED = "NOT EXISTS (SELECT 1 FROM pel.emergency_state WHERE active)"
"""For the job claim and the scheduler: their own query refuses while a stop is in force."""


@dataclass(frozen=True)
class EmergencyStatus:
    active: bool
    since: datetime | None
    set_by: str | None
    lifted_at: datetime | None
    lifted_by: str | None


class EmergencyState:
    """The flag as the gateway sees it: read from the database at most once a second, and set at
    once in this process when this gateway carries out the stop itself."""

    def __init__(self, engine: Engine, clock: Clock,
                 monotonic: Callable[[], float] = time.monotonic) -> None:  # fmt: skip
        self._engine = engine
        self._clock = clock
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._cached: tuple[float, bool] | None = None

    def active(self) -> bool:
        now = self._monotonic()
        with self._lock:
            if self._cached is not None and now - self._cached[0] < CACHE_SECONDS:
                return self._cached[1]
        try:
            with self._engine.connect() as db:
                found = bool(db.execute(ACTIVE).scalar_one())
        except Exception:
            return True  # cannot tell: fail closed
        with self._lock:
            self._cached = (now, found)
        return found

    def confirmed(self) -> bool:
        """True only when the flag was read as set. For stopping running work: a database that
        does not answer for a moment refuses new calls (``active``) but ends nothing."""
        now = self._monotonic()
        with self._lock:
            if self._cached is not None and now - self._cached[0] < CACHE_SECONDS:
                return self._cached[1]
        try:
            with self._engine.connect() as db:
                found = bool(db.execute(ACTIVE).scalar_one())
        except Exception:
            return False
        with self._lock:
            self._cached = (now, found)
        return found

    def set(self, by: str) -> None:
        """Set the stop (the gateway carrying out an operator command). Never lifts it."""
        with self._engine.begin() as db:
            db.execute(text(
                "UPDATE pel.emergency_state SET active = true, since = coalesce("
                "CASE WHEN active THEN since END, :now), set_by = CASE WHEN active THEN set_by "
                "ELSE :by END"
            ), {"now": self._clock(), "by": by})  # fmt: skip
        with self._lock:
            self._cached = (self._monotonic(), True)


def status(engine: Engine) -> EmergencyStatus:
    with engine.connect() as db:
        row = db.execute(text(
            "SELECT active, since, set_by, lifted_at, lifted_by FROM pel.emergency_state"
        )).one()  # fmt: skip
    return EmergencyStatus(bool(row.active), row.since, row.set_by, row.lifted_at, row.lifted_by)


def request_stop(engine: Engine, by: str) -> str:
    """The owner's ``pelctl emergency-stop``: set the flag now and ask the gateway to cancel
    and stop everything. Returns the command id (or ``already_pending``)."""
    name = _name(by)
    with engine.begin() as db:
        db.execute(text(
            "UPDATE pel.emergency_state SET active = true, since = coalesce(CASE WHEN active "
            "THEN since END, now()), set_by = CASE WHEN active THEN set_by ELSE :by END"
        ), {"by": f"pelctl:{name}"})  # fmt: skip
    command_id = f"cmd-{secrets.token_hex(16)}"
    try:
        with engine.begin() as db:
            db.execute(text(
                "INSERT INTO pel.operator_commands (id, action, target, tenant_id, requested_by) "
                "VALUES (:id, 'emergency_stop', '', 'machine', :by)"
            ), {"id": command_id, "by": f"pelctl:{name}"})  # fmt: skip
    except IntegrityError:
        return "already_pending"
    return command_id


def lift(engine: Engine, by: str) -> bool:
    """The owner's ``pelctl resume``. Returns False if no stop was in force."""
    name = _name(by)
    with engine.begin() as db:
        changed = db.execute(text(
            "UPDATE pel.emergency_state SET active = false, lifted_at = now(), lifted_by = :by "
            "WHERE active"
        ), {"by": f"pelctl:{name}"}).rowcount  # fmt: skip
        # Stop requests never expire on their own, so those made before the owner resumed end
        # here: they must not stop the Spark again.
        db.execute(text(
            "UPDATE pel.operator_commands SET status = 'expired', outcome = 'resumed', "
            "finished_at = now() WHERE action = 'emergency_stop' AND status = 'pending'"
        ))  # fmt: skip
    return bool(changed)


def _name(by: str) -> str:
    name = by.strip()
    if not name or len(name) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError("--by names the person (at most 64 characters)")
    return name
