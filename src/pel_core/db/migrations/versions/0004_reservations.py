"""P3.6 resource reservations.

Unified memory on the Spark is shared by CPU, GPU and the operating system, so admission reserves
memory before anything loads or runs (blueprint 13.2). Reservations expire unless renewed, so a
crashed holder's memory is reclaimed. ``pel_app`` may create, renew and release reservations but
never delete them.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.reservations (
    id               text PRIMARY KEY CHECK (id ~ '^rsv-[0-9a-f]{32}$'),
    holder_kind      text NOT NULL CHECK (holder_kind IN ('job', 'app')),
    holder_id        text NOT NULL,
    memory_mib       integer NOT NULL CHECK (memory_mib > 0),
    created_at       timestamptz NOT NULL,
    expires_at       timestamptz NOT NULL,
    released_at      timestamptz,
    released_reason  text CHECK (released_reason ~ '^[a-z][a-z0-9_]{0,63}$')
);
CREATE INDEX reservations_active_idx ON pel.reservations (expires_at) WHERE released_at IS NULL;

REVOKE ALL ON pel.reservations FROM PUBLIC;
GRANT SELECT, INSERT ON pel.reservations TO pel_app;
GRANT UPDATE (expires_at, released_at, released_reason) ON pel.reservations TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.reservations;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
