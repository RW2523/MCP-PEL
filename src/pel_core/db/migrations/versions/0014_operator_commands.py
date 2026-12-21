"""E1.3 operator commands: the console asks, the gateway acts (ADR-0020).

The console (admin authority) may record a request to unload an application or clean up
storage. It cannot stop a container or delete a file itself: the gateway, the only controller of
applications and storage, picks pending requests up in its housekeeping, carries them out under
its own rules (an application a job is using is never stopped) and records the result.
At most one request per action and target can be pending at a time.

Revision ID: 0014
Revises: 0013
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.operator_commands (
    id            text PRIMARY KEY CHECK (id ~ '^cmd-[0-9a-f]{32}$'),
    action        text NOT NULL CHECK (action IN ('unload_app', 'storage_cleanup')),
    target        text NOT NULL DEFAULT '' CHECK (target ~ '^([a-z][a-z0-9-]{0,63})?$'),
    tenant_id     text NOT NULL,
    requested_by  text NOT NULL,
    requested_at  timestamptz NOT NULL DEFAULT now(),
    status        text NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'done', 'refused', 'failed', 'expired')),
    outcome       text CHECK (outcome ~ '^[a-z][a-z0-9_]{0,63}$'),
    counts        jsonb,
    finished_at   timestamptz,
    CHECK ((action = 'unload_app') = (target <> ''))
);
CREATE UNIQUE INDEX operator_commands_one_pending
    ON pel.operator_commands (action, target) WHERE status = 'pending';
CREATE INDEX operator_commands_recent ON pel.operator_commands (requested_at DESC);

REVOKE ALL ON pel.operator_commands FROM PUBLIC;
GRANT SELECT ON pel.operator_commands TO pel_console;
GRANT INSERT (id, action, target, tenant_id, requested_by) ON pel.operator_commands
    TO pel_console;
GRANT SELECT ON pel.operator_commands TO pel_app;
GRANT UPDATE (status, outcome, counts, finished_at) ON pel.operator_commands TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.operator_commands;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
