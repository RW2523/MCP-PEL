"""P6.3 approval requests, bound to an exact plan digest, scope and expiry.

Authority is split by column: ``pel_app`` (the gateway) may create a request and mark an approved
one as used by one job; it has no privilege on the decision columns, so the gateway cannot approve
anything. Decisions are made by an operator through ``pelctl`` (the migrator role); the console
for them comes in P8.

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.approvals (
    id            text PRIMARY KEY CHECK (id ~ '^apr-[0-9a-f]{32}$'),
    tenant_id     text NOT NULL REFERENCES pel.tenants (id),
    user_id       text NOT NULL REFERENCES pel.users (id),
    agent_id      text,
    plan_digest   text NOT NULL CHECK (plan_digest ~ '^[0-9a-f]{64}$'),
    scope         jsonb NOT NULL,
    requested_at  timestamptz NOT NULL,
    expires_at    timestamptz NOT NULL CHECK (expires_at > requested_at),
    decision      text CHECK (decision IN ('approved', 'denied')),
    decided_by    text CHECK (decided_by ~ '^[a-z][a-z0-9_.-]{0,63}$'),
    decided_at    timestamptz,
    used_at       timestamptz,
    used_job_id   text REFERENCES pel.jobs (id),
    CHECK ((decision IS NULL) = (decided_at IS NULL) AND (decision IS NULL) = (decided_by IS NULL)),
    CHECK (used_at IS NULL OR decision = 'approved')
);
CREATE INDEX approvals_owner_idx ON pel.approvals (tenant_id, user_id, plan_digest);

REVOKE ALL ON pel.approvals FROM PUBLIC;
GRANT SELECT ON pel.approvals TO pel_app;
-- Column-level: the gateway can never write a decision, not even when inserting.
GRANT INSERT (id, tenant_id, user_id, agent_id, plan_digest, scope, requested_at, expires_at)
    ON pel.approvals TO pel_app;
GRANT UPDATE (used_at, used_job_id) ON pel.approvals TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.approvals;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
