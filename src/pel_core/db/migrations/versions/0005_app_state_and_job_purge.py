"""P4.3 application lifecycle state and job payload retention.

``app_instances`` holds each application's current state and the gateway process (controller)
that manages it; ``app_events`` is its append-only history. A gateway that starts after a crash
reads them to find applications the previous one left running. ``jobs.purged_at`` marks jobs
whose request and result were erased after the retention period; the row itself stays for
the audit trail. ``pel_app`` may insert and update state, append events, never delete.

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

STATES = (
    "'registered', 'incompatible', 'starting', 'ready', 'unhealthy', 'stopping', 'stopped', "
    "'failed'"
)

UPGRADE = rf"""
CREATE TABLE pel.app_instances (
    app_id          text PRIMARY KEY CHECK (app_id ~ '^[a-z][a-z0-9-]{{0,63}}$'),
    state           text NOT NULL CHECK (state IN ({STATES})),
    controller_id   text NOT NULL CHECK (controller_id ~ '^gw-[0-9a-f]{{12}}$'),
    reservation_id  text CHECK (reservation_id ~ '^rsv-[0-9a-f]{{32}}$'),
    failures        integer NOT NULL DEFAULT 0 CHECK (failures >= 0),
    updated_at      timestamptz NOT NULL
);

CREATE TABLE pel.app_events (
    seq            bigserial PRIMARY KEY,
    app_id         text NOT NULL,
    at             timestamptz NOT NULL,
    from_state     text CHECK (from_state IN ({STATES})),
    to_state       text NOT NULL CHECK (to_state IN ({STATES})),
    controller_id  text NOT NULL CHECK (controller_id ~ '^gw-[0-9a-f]{{12}}$'),
    reason         text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{{0,63}}$')
);
CREATE INDEX app_events_app_idx ON pel.app_events (app_id, seq);

ALTER TABLE pel.jobs ADD COLUMN purged_at timestamptz;
CREATE INDEX jobs_purge_idx ON pel.jobs (updated_at)
    WHERE purged_at IS NULL AND state IN ('succeeded', 'failed', 'canceled', 'timed_out');

REVOKE ALL ON pel.app_instances, pel.app_events FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON pel.app_instances TO pel_app;
GRANT SELECT, INSERT ON pel.app_events TO pel_app;
GRANT USAGE ON SEQUENCE pel.app_events_seq_seq TO pel_app;
"""

DOWNGRADE = r"""
DROP INDEX pel.jobs_purge_idx;
ALTER TABLE pel.jobs DROP COLUMN purged_at;
DROP TABLE pel.app_events;
DROP TABLE pel.app_instances;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
