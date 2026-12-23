"""Final stabilization: severe violations alert an administrator and quarantine the job.

Blueprint (threat model): "Severe violations fail closed, emit non-sensitive reason, alert
authorized administrator and quarantine affected job." ``pel.security_incidents`` records what
happened in codes only (kind, capability, job, tenant), never content; the gateway writes,
the console reads (it raises a critical alert). ``pel.artifacts.quarantined_at`` withholds a
quarantined job's stored files from every reader.
"""

from __future__ import annotations

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.security_incidents (
    id          text PRIMARY KEY CHECK (id ~ '^inc-[0-9a-f]{32}$'),
    at          timestamptz NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('forged_or_expired_grant', 'confinement_failed',
                    'output_schema_violation', 'egress_refused')),
    capability  text CHECK (capability ~ '^[a-z][a-z0-9_]{0,63}$'),
    job_id      text CHECK (job_id ~ '^job-[0-9a-f]{32}$'),
    tenant_id   text,
    reason      text NOT NULL CHECK (reason ~ '^[a-z][a-z0-9_]{0,63}$'),
    quarantined boolean NOT NULL DEFAULT false
);
CREATE INDEX security_incidents_recent ON pel.security_incidents (at DESC);
REVOKE ALL ON pel.security_incidents FROM PUBLIC;
GRANT SELECT, INSERT ON pel.security_incidents TO pel_app;
GRANT SELECT ON pel.security_incidents TO pel_console;
ALTER TABLE pel.artifacts ADD COLUMN quarantined_at timestamptz;
GRANT UPDATE (quarantined_at) ON pel.artifacts TO pel_app;
"""

DOWNGRADE = r"""
REVOKE UPDATE (quarantined_at) ON pel.artifacts FROM pel_app;
ALTER TABLE pel.artifacts DROP COLUMN quarantined_at;
DROP TABLE pel.security_incidents;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
