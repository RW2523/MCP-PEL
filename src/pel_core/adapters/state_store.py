"""Lifecycle state in PostgreSQL (P4.3): each application's current state and its history.

Write-through: every transition the lifecycle manager makes is recorded before it returns. A
gateway that starts after a crash reads the stored state to find applications its predecessor
left running.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import Engine, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from pel_core.adapters.lifecycle import AppState
from pel_core.clock import Clock
from pel_core.db.tables import app_events, app_instances


@dataclass(frozen=True)
class StoredApp:
    app_id: str
    state: AppState
    controller_id: str
    reservation_id: str | None


class AppStateStore(Protocol):
    def load(self, app_id: str) -> StoredApp | None: ...

    def record(
        self,
        app_id: str,
        from_state: AppState | None,
        to_state: AppState,
        *,
        controller_id: str,
        reason: str,
        reservation_id: str | None,
        failures: int,
    ) -> None: ...


class PostgresAppStateStore:
    def __init__(self, engine: Engine, clock: Clock) -> None:
        self._engine = engine
        self._clock = clock

    def load(self, app_id: str) -> StoredApp | None:
        with self._engine.connect() as db:
            row = db.execute(
                select(app_instances).where(app_instances.c.app_id == app_id)
            ).one_or_none()
        if row is None:
            return None
        return StoredApp(row.app_id, AppState(row.state), row.controller_id, row.reservation_id)

    def record(
        self,
        app_id: str,
        from_state: AppState | None,
        to_state: AppState,
        *,
        controller_id: str,
        reason: str,
        reservation_id: str | None,
        failures: int,
    ) -> None:
        now = self._clock()
        values = {
            "state": to_state.value,
            "controller_id": controller_id,
            "reservation_id": reservation_id,
            "failures": failures,
            "updated_at": now,
        }
        with self._engine.begin() as db:
            db.execute(
                pg_insert(app_instances)
                .values(app_id=app_id, **values)
                .on_conflict_do_update(index_elements=[app_instances.c.app_id], set_=values)
            )
            db.execute(
                insert(app_events).values(
                    app_id=app_id,
                    at=now,
                    from_state=from_state.value if from_state is not None else None,
                    to_state=to_state.value,
                    controller_id=controller_id,
                    reason=reason,
                )
            )
