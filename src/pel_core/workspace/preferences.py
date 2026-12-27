"""Workspace preferences (W1, ADR-0035): closed choices per person, in ``pel.user_preferences``."""

from __future__ import annotations

from typing import Literal, Protocol

from sqlalchemy import Engine, text

from pel_core.clock import Clock, utc_now
from pel_core.schemas import Contract


class Preferences(Contract):
    theme: Literal["system", "light", "dark"] = "system"
    text_preference: Literal["quality", "speed"] = "quality"
    """The default for ``generate_text``'s ``preference`` in the workspace (F2)."""
    reduce_motion: bool = False
    memory_enabled: bool = False
    """Use the person's saved notes as context for their own text messages (W2). Off by default;
    only where ``workspace_memory`` is permitted."""
    notify_finished: bool = False
    """Tell the person, on an open workspace page, that a job finished (W5, ADR-0044). The text is
    fixed and never names the tool, an input or a result."""


class PreferenceStore(Protocol):
    def get(self, tenant_id: str, user_id: str) -> Preferences: ...

    def put(self, tenant_id: str, user_id: str, preferences: Preferences) -> None: ...


_GET = text(
    "SELECT theme, text_preference, reduce_motion, memory_enabled, notify_finished "
    "FROM pel.user_preferences "
    "WHERE tenant_id = :t AND user_id = :u"
)
_PUT = text(
    """
    INSERT INTO pel.user_preferences
        (tenant_id, user_id, theme, text_preference, reduce_motion, memory_enabled,
         notify_finished, updated_at)
    VALUES (:t, :u, :theme, :text, :motion, :memory, :notify, :at)
    ON CONFLICT (tenant_id, user_id) DO UPDATE SET
        theme = excluded.theme, text_preference = excluded.text_preference,
        reduce_motion = excluded.reduce_motion, memory_enabled = excluded.memory_enabled,
        notify_finished = excluded.notify_finished,
        updated_at = excluded.updated_at
    """
)


class PostgresPreferences:
    def __init__(self, engine: Engine, clock: Clock = utc_now) -> None:
        self._engine = engine
        self._clock = clock

    def get(self, tenant_id: str, user_id: str) -> Preferences:
        with self._engine.connect() as db:
            row = db.execute(_GET, {"t": tenant_id, "u": user_id}).first()
        if row is None:
            return Preferences()
        return Preferences(
            theme=row.theme,
            text_preference=row.text_preference,
            reduce_motion=row.reduce_motion,
            memory_enabled=row.memory_enabled,
            notify_finished=row.notify_finished,
        )

    def put(self, tenant_id: str, user_id: str, preferences: Preferences) -> None:
        with self._engine.begin() as db:
            db.execute(_PUT, {
                "t": tenant_id, "u": user_id, "theme": preferences.theme,
                "text": preferences.text_preference, "motion": preferences.reduce_motion,
                "memory": preferences.memory_enabled, "notify": preferences.notify_finished,
                "at": self._clock(),
            })  # fmt: skip


class MemoryPreferences:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], Preferences] = {}

    def get(self, tenant_id: str, user_id: str) -> Preferences:
        return self._rows.get((tenant_id, user_id), Preferences())

    def put(self, tenant_id: str, user_id: str, preferences: Preferences) -> None:
        self._rows[(tenant_id, user_id)] = preferences
