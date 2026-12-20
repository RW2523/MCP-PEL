"""Alembic environment. Always connects as pel_migrator; never as the superuser or the app."""

from __future__ import annotations

from alembic import context

from pel_core.db.engine import make_engine
from pel_core.settings import Settings


def run_migrations_online() -> None:
    engine = make_engine(Settings(), "migrator", pool_size=1)
    with engine.connect() as connection:
        # Objects are created as pel_owner, so the login role owns nothing directly.
        connection.exec_driver_sql("SET ROLE pel_owner")
        # The version table lives in the pel schema, so it must exist before Alembic looks.
        connection.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS pel AUTHORIZATION pel_owner")
        connection.commit()
        context.configure(connection=connection, version_table_schema="pel")
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline migrations are not supported; run against the database")
run_migrations_online()
