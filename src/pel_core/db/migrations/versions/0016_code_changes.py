"""E3 coder: changes the coder proposes, and what became of them (ADR-0023).

A coding job that changed its copy of a repository records one proposed change: the repository,
the committed base it started from, the SHA-256 of the exact diff and the private artifact holding
it. Applying it is a separate, approved job; the row then records the new branch and commit. The
gateway's role can add and update rows but never delete them; the console may read them.

Revision ID: 0016
Revises: 0015
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.code_changes (
    id            text PRIMARY KEY CHECK (id ~ '^chg-[0-9a-f]{32}$'),
    tenant_id     text NOT NULL REFERENCES pel.tenants (id),
    user_id       text NOT NULL REFERENCES pel.users (id),
    agent_id      text,
    job_id        text NOT NULL REFERENCES pel.jobs (id),
    repository    text NOT NULL CHECK (repository ~ '^[a-z][a-z0-9_]{2,40}$'),
    base_commit   text NOT NULL CHECK (base_commit ~ '^[0-9a-f]{40}([0-9a-f]{24})?$'),
    diff_sha256   text NOT NULL CHECK (diff_sha256 ~ '^[0-9a-f]{64}$'),
    artifact_id   text NOT NULL REFERENCES pel.artifacts (id),
    files         integer NOT NULL CHECK (files BETWEEN 1 AND 2000),
    added         integer NOT NULL CHECK (added >= 0),
    removed       integer NOT NULL CHECK (removed >= 0),
    label         text NOT NULL CHECK (label IN ('L0', 'L1', 'L2', 'L3')),
    status        text NOT NULL DEFAULT 'proposed'
                  CHECK (status IN ('proposed', 'applied', 'failed')),
    outcome       text CHECK (outcome ~ '^[a-z][a-z0-9_]{0,63}$'),
    branch        text CHECK (branch ~ '^pel-coder/chg-[0-9a-f]{32}$'),
    commit_sha    text CHECK (commit_sha ~ '^[0-9a-f]{40}([0-9a-f]{24})?$'),
    apply_job_id  text REFERENCES pel.jobs (id),
    created_at    timestamptz NOT NULL,
    expires_at    timestamptz NOT NULL,
    applied_at    timestamptz,
    CHECK ((status = 'applied') = (commit_sha IS NOT NULL)),
    CHECK (expires_at > created_at)
);
CREATE UNIQUE INDEX code_changes_one_per_job ON pel.code_changes (job_id);
CREATE INDEX code_changes_owner ON pel.code_changes (tenant_id, user_id, created_at DESC);

REVOKE ALL ON pel.code_changes FROM PUBLIC;
GRANT SELECT, INSERT ON pel.code_changes TO pel_app;
GRANT UPDATE (status, outcome, branch, commit_sha, apply_job_id, applied_at)
    ON pel.code_changes TO pel_app;
GRANT SELECT ON pel.code_changes TO pel_console;
"""

DOWNGRADE = r"""
DROP TABLE pel.code_changes;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
