"""Stabilization: memory waits never reuse a fencing token; fair claiming counts real starts.

- ``jobs.deferrals`` counts the times a claimed job was given back to wait for memory. The
  ``attempts`` fencing token only goes up; real attempts are ``attempts - deferrals``.
- A partial index on the "moved to running" events keeps the per-owner start count cheap as the
  log grows. The index on ``jobs.updated_at`` from 0008 stays for admission counts.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


UPGRADE = r"""
ALTER TABLE pel.jobs ADD COLUMN deferrals integer NOT NULL DEFAULT 0
    CHECK (deferrals >= 0 AND deferrals <= attempts);
GRANT SELECT (deferrals) ON pel.jobs TO pel_console;
CREATE INDEX job_events_started_idx ON pel.job_events (at, job_id) WHERE to_state = 'running';
"""

DOWNGRADE = r"""
DROP INDEX pel.job_events_started_idx;
REVOKE SELECT (deferrals) ON pel.jobs FROM pel_console;
ALTER TABLE pel.jobs DROP COLUMN deferrals;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
