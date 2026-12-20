"""P3.1 durable jobs and their outbox.

``pel_app`` may insert and update jobs (it runs the queue) but never delete them, and may only
append to the outbox and mark events delivered. Job rows hold metadata and, until the artifact
store arrives (P3.4), a small result object for the mock capability only.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.jobs (
    id                text PRIMARY KEY CHECK (id ~ '^job-[0-9a-f]{32}$'),
    tenant_id         text NOT NULL REFERENCES pel.tenants (id),
    user_id           text NOT NULL REFERENCES pel.users (id),
    agent_id          text,
    client_id         text NOT NULL,
    grant_id          text,
    capability        text NOT NULL,
    side_effect       text NOT NULL
        CHECK (side_effect IN ('none', 'private_write', 'external_effect', 'admin')),
    request_digest    text NOT NULL CHECK (request_digest ~ '^[0-9a-f]{64}$'),
    request           jsonb NOT NULL,
    idempotency_key   text NOT NULL CHECK (length(idempotency_key) BETWEEN 8 AND 128),
    state             text NOT NULL CHECK (state IN ('queued', 'running', 'retry_wait',
                          'cancel_requested', 'succeeded', 'failed', 'canceled', 'timed_out')),
    attempts          integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts      integer NOT NULL CHECK (max_attempts BETWEEN 1 AND 10),
    lease_owner       text,
    lease_expires_at  timestamptz,
    not_before        timestamptz NOT NULL,
    deadline          timestamptz NOT NULL,
    created_at        timestamptz NOT NULL,
    updated_at        timestamptz NOT NULL,
    result            jsonb,
    error_code        text,
    UNIQUE (tenant_id, user_id, idempotency_key),
    CHECK ((state IN ('running', 'cancel_requested')) = (lease_owner IS NOT NULL))
);
CREATE INDEX jobs_claim_idx ON pel.jobs (state, not_before, created_at);
CREATE INDEX jobs_lease_idx ON pel.jobs (lease_expires_at) WHERE lease_owner IS NOT NULL;

CREATE TABLE pel.job_events (
    seq           bigserial PRIMARY KEY,
    job_id        text NOT NULL REFERENCES pel.jobs (id),
    at            timestamptz NOT NULL,
    from_state    text,
    to_state      text NOT NULL,
    reason        text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    delivered_at  timestamptz
);
CREATE INDEX job_events_pending_idx ON pel.job_events (seq) WHERE delivered_at IS NULL;

REVOKE ALL ON pel.jobs, pel.job_events FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON pel.jobs TO pel_app;
GRANT SELECT, INSERT ON pel.job_events TO pel_app;
GRANT UPDATE (delivered_at) ON pel.job_events TO pel_app;
GRANT USAGE ON SEQUENCE pel.job_events_seq_seq TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.job_events, pel.jobs;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
