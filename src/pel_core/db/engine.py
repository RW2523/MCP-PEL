"""Database engines, one per role.

``app``      the gateway's control plane: registry reads, ledger, receipts, audit.
``query``    may only execute the registered aggregate function.
``migrator`` schema migrations and synthetic fixture loading; never used by the gateway.
``hr``       the HR managed view: may only execute the two HR record functions (2026-12-23).
``console``  the operator console (admin authority, P8): job metadata by column, app state,
             reservations, audit; writes approval decisions and its own audit events only.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import URL

from pel_core.secrets import read_secret
from pel_core.settings import Settings

Role = Literal["app", "query", "migrator", "console", "hr"]

_USERS: dict[Role, tuple[str, str]] = {
    "app": ("pel_app", "pg_app"),
    "query": ("pel_query", "pg_query"),
    "migrator": ("pel_migrator", "pg_migrator"),
    "console": ("pel_console", "pg_console"),
    "hr": ("pel_hr", "pg_hr"),
}

_STATEMENT_TIMEOUT_MS: dict[Role, int] = {
    "app": 5_000, "query": 5_000, "migrator": 600_000, "console": 5_000, "hr": 5_000,
}  # fmt: skip


def database_url(settings: Settings, role: Role) -> URL:
    """The connection URL for ``role``. Its string form masks the password."""
    user, secret_name = _USERS[role]
    return URL.create(
        "postgresql+psycopg",
        username=user,
        password=read_secret(settings.secrets_dir, secret_name),
        host=settings.db_host,
        port=settings.db_port,
        database=settings.db_name,
    )


def make_engine(settings: Settings, role: Role, *, pool_size: int = 5) -> Engine:
    return create_engine(
        database_url(settings, role),
        pool_size=pool_size,
        max_overflow=pool_size,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={
            "application_name": f"mcp-pel-{role}",
            "connect_timeout": 5,
            "options": f"-c statement_timeout={_STATEMENT_TIMEOUT_MS[role]}",
        },
    )
