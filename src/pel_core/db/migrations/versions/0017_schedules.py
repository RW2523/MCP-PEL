"""E5a scheduled tasks: a person's recurring job, run under their live grant (ADR-0025).

A schedule names one allowed capability and its arguments, a rhythm (every N minutes, or daily at
a time in a time zone) and the grant it was created under. Each due run calls the capability for
the owner exactly as a direct call would, through the gateway's one authorization path; the
result is an ordinary job. When the grant ends, the schedule ends, and its arguments are erased.
The console may read a schedule's metadata, never its arguments.

Revision ID: 0017
Revises: 0016
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.schedules (
    id             text PRIMARY KEY CHECK (id ~ '^sch-[0-9a-f]{32}$'),
    tenant_id      text NOT NULL REFERENCES pel.tenants (id),
    user_id        text NOT NULL REFERENCES pel.users (id),
    agent_id       text,
    client_id      text NOT NULL,
    grant_id       text NOT NULL REFERENCES pel.grants (id),
    capability     text NOT NULL
                   CHECK (capability IN ('run_workflow', 'run_agent', 'ask', 'generate_text')),
    arguments      jsonb NOT NULL,
    every_minutes  integer CHECK (every_minutes BETWEEN 15 AND 10080),
    daily_at       text CHECK (daily_at ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
    timezone       text NOT NULL DEFAULT 'UTC' CHECK (timezone ~ '^[A-Za-z_]+(/[A-Za-z0-9_+-]+)*$'),
    max_runs       integer NOT NULL CHECK (max_runs BETWEEN 1 AND 500),
    runs           integer NOT NULL DEFAULT 0,
    failures       integer NOT NULL DEFAULT 0,
    next_run_at    timestamptz,
    status         text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'ended')),
    ended_reason   text CHECK (ended_reason ~ '^[a-z][a-z0-9_]{0,40}$'),
    created_at     timestamptz NOT NULL,
    ended_at       timestamptz,
    CHECK ((every_minutes IS NULL) <> (daily_at IS NULL)),
    CHECK ((status = 'active') = (next_run_at IS NOT NULL))
);
CREATE INDEX schedules_due ON pel.schedules (next_run_at) WHERE status = 'active';
CREATE INDEX schedules_owner ON pel.schedules (tenant_id, user_id, created_at DESC);

CREATE TABLE pel.schedule_runs (
    schedule_id  text NOT NULL REFERENCES pel.schedules (id),
    seq          integer NOT NULL,
    at           timestamptz NOT NULL,
    outcome      text NOT NULL CHECK (outcome ~ '^[a-z][a-z0-9_]{0,40}$'),
    job_id       text REFERENCES pel.jobs (id),
    PRIMARY KEY (schedule_id, seq)
);

REVOKE ALL ON pel.schedules, pel.schedule_runs FROM PUBLIC;
GRANT SELECT, INSERT ON pel.schedules, pel.schedule_runs TO pel_app;
GRANT UPDATE (arguments, runs, failures, next_run_at, status, ended_reason, ended_at)
    ON pel.schedules TO pel_app;
GRANT SELECT (id, tenant_id, user_id, capability, every_minutes, daily_at, timezone, max_runs,
              runs, failures, next_run_at, status, ended_reason, created_at, ended_at)
    ON pel.schedules TO pel_console;
GRANT SELECT ON pel.schedule_runs TO pel_console;
"""

DOWNGRADE = r"""
DROP TABLE pel.schedule_runs;
DROP TABLE pel.schedules;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
