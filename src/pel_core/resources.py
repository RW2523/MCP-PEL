"""Resource reservations and admission (P3.6, blueprint 13.2).

DGX Spark's CPU, GPU and operating system share one pool of memory, and ``nvidia-smi`` reports GPU
memory as N/A, so admission is based on two independent checks, both conservative:

1. **Accounting**: active reservations plus the request must fit in total memory minus a fixed
   headroom kept for the operating system and the control plane;
2. **Live check**: the operating system's ``MemAvailable`` minus the request must stay above that
   headroom, so memory used outside MCP-PEL (other workloads on this Spark) is respected.

Reservations expire unless renewed, so the memory of a crashed holder comes back on its own.
Admission is serialized by one advisory lock, so concurrent requests cannot over-commit.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from sqlalchemy import Connection, Engine, func, insert, select, update

from pel_core.clock import Clock
from pel_core.db.tables import reservations

HolderKind = Literal["job", "app"]
DEFAULT_HEADROOM_MIB = 16 * 1024


def meminfo_mib(field: str) -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith(f"{field}:"):
            return int(line.split()[1]) // 1024
    raise RuntimeError(f"{field} not in /proc/meminfo")


@dataclass(frozen=True)
class Reservation:
    id: str
    holder_kind: str
    holder_id: str
    memory_mib: int
    expires_at: datetime


class ResourceLedger:
    def __init__(
        self,
        engine: Engine,
        clock: Clock,
        *,
        capacity_mib: int | None = None,
        headroom_mib: int = DEFAULT_HEADROOM_MIB,
        available_mib: Callable[[], int] | None = None,
    ) -> None:
        self._engine = engine
        self._clock = clock
        self.capacity_mib = capacity_mib if capacity_mib is not None else meminfo_mib("MemTotal")
        self.headroom_mib = headroom_mib
        self._available = available_mib or (lambda: meminfo_mib("MemAvailable"))

    def _expire(self, db: Connection, now: datetime) -> None:
        db.execute(
            update(reservations)
            .where(reservations.c.released_at.is_(None), reservations.c.expires_at <= now)
            .values(released_at=now, released_reason="expired")
        )

    def reserve(
        self, kind: HolderKind, holder_id: str, memory_mib: int, ttl: timedelta
    ) -> Reservation | None:
        """Reserve memory, or return None if it would over-commit. Never waits."""
        if memory_mib <= 0:
            raise ValueError("memory_mib must be positive")
        now = self._clock()
        with self._engine.begin() as db:
            db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("mcp-pel/rsv", 5))))
            self._expire(db, now)
            used = db.execute(
                select(func.coalesce(func.sum(reservations.c.memory_mib), 0)).where(
                    reservations.c.released_at.is_(None)
                )
            ).scalar_one()
            if int(used) + memory_mib > self.capacity_mib - self.headroom_mib:
                return None
            if self._available() - memory_mib < self.headroom_mib:
                return None
            reservation = Reservation(
                id=f"rsv-{secrets.token_hex(16)}",
                holder_kind=kind,
                holder_id=holder_id,
                memory_mib=memory_mib,
                expires_at=now + ttl,
            )
            db.execute(
                insert(reservations).values(
                    id=reservation.id,
                    holder_kind=kind,
                    holder_id=holder_id,
                    memory_mib=memory_mib,
                    created_at=now,
                    expires_at=reservation.expires_at,
                )
            )
        return reservation

    def would_fit(self, memory_mib: int) -> bool:
        """Whether ``reserve`` would grant this much now (E7, a forecast only: nothing is
        reserved, and the answer may be stale a moment later; admission still decides)."""
        now = self._clock()
        with self._engine.connect() as db:
            used = db.execute(
                select(func.coalesce(func.sum(reservations.c.memory_mib), 0)).where(
                    reservations.c.released_at.is_(None), reservations.c.expires_at > now
                )
            ).scalar_one()
        return (
            int(used) + memory_mib <= self.capacity_mib - self.headroom_mib
            and self._available() - memory_mib >= self.headroom_mib
        )

    def renew(self, reservation: Reservation, ttl: timedelta) -> bool:
        now = self._clock()
        with self._engine.begin() as db:
            changed = db.execute(
                update(reservations)
                .where(
                    reservations.c.id == reservation.id,
                    reservations.c.released_at.is_(None),
                    reservations.c.expires_at > now,
                )
                .values(expires_at=now + ttl)
            ).rowcount
        return bool(changed)

    def release(self, reservation: Reservation, reason: str = "released") -> None:
        with self._engine.begin() as db:
            db.execute(
                update(reservations)
                .where(reservations.c.id == reservation.id, reservations.c.released_at.is_(None))
                .values(released_at=self._clock(), released_reason=reason)
            )

    def release_holder(self, kind: HolderKind, holder_id: str, reason: str) -> int:
        """Release every active reservation of one holder (recovery after a crash)."""
        with self._engine.begin() as db:
            return int(
                db.execute(
                    update(reservations)
                    .where(
                        reservations.c.holder_kind == kind,
                        reservations.c.holder_id == holder_id,
                        reservations.c.released_at.is_(None),
                    )
                    .values(released_at=self._clock(), released_reason=reason)
                ).rowcount
            )

    def used_mib(self) -> int:
        now = self._clock()
        with self._engine.begin() as db:
            self._expire(db, now)
            used = db.execute(
                select(func.coalesce(func.sum(reservations.c.memory_mib), 0)).where(
                    reservations.c.released_at.is_(None)
                )
            ).scalar_one()
        return int(used)
