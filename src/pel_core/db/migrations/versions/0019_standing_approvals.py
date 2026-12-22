"""E5b: standing approvals: one decision covering a limited number of runs (ADR-0027).

An approval was single-use: consumed by one job. A standing approval, for a template that says so,
is bound to the same exact plan digest and owner, and covers up to ``max_uses`` runs until it
expires (at most 30 days). Each use is recorded with its job, so the gated step can check that
this job holds a use. Single-use approvals are unchanged (``max_uses`` = 1).

Revision ID: 0019
Revises: 0018
"""

from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

UPGRADE = r"""
ALTER TABLE pel.approvals ADD COLUMN max_uses integer NOT NULL DEFAULT 1
    CHECK (max_uses BETWEEN 1 AND 500);
ALTER TABLE pel.approvals ADD COLUMN uses integer NOT NULL DEFAULT 0
    CHECK (uses >= 0 AND uses <= max_uses);
CREATE TABLE pel.approval_uses (
    approval_id  text NOT NULL REFERENCES pel.approvals (id),
    job_id       text NOT NULL REFERENCES pel.jobs (id),
    at           timestamptz NOT NULL,
    PRIMARY KEY (approval_id, job_id)
);
REVOKE ALL ON pel.approval_uses FROM PUBLIC;
GRANT SELECT, INSERT ON pel.approval_uses TO pel_app;
GRANT UPDATE (uses) ON pel.approvals TO pel_app;
GRANT INSERT (max_uses) ON pel.approvals TO pel_app;
GRANT SELECT ON pel.approval_uses TO pel_console;
"""

DOWNGRADE = r"""
REVOKE INSERT (max_uses) ON pel.approvals FROM pel_app;
DROP TABLE pel.approval_uses;
ALTER TABLE pel.approvals DROP COLUMN uses;
ALTER TABLE pel.approvals DROP COLUMN max_uses;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
