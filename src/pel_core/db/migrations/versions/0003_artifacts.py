"""P3.4 private artifact store metadata.

Files live outside the repository under an owner-only directory; this table records who owns
each one, its digest and expiry. ``pel_app`` may insert rows and mark them deleted, never change
ownership or digests, and never delete rows (the record of an artifact outlives its bytes).

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.artifacts (
    id            text PRIMARY KEY CHECK (id ~ '^art-[0-9a-f]{32}$'),
    tenant_id     text NOT NULL REFERENCES pel.tenants (id),
    user_id       text NOT NULL REFERENCES pel.users (id),
    agent_id      text,
    job_id        text REFERENCES pel.jobs (id),
    media_type    text NOT NULL
        CHECK (media_type IN ('application/json', 'text/plain', 'image/png')),
    size_bytes    bigint NOT NULL CHECK (size_bytes >= 0),
    sha256        text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    storage_name  text NOT NULL UNIQUE CHECK (storage_name ~ '^[0-9a-f]{48}$'),
    label         text NOT NULL CHECK (label IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    created_at    timestamptz NOT NULL,
    expires_at    timestamptz NOT NULL CHECK (expires_at > created_at),
    deleted_at    timestamptz
);
CREATE INDEX artifacts_owner_idx ON pel.artifacts (tenant_id, user_id);
CREATE INDEX artifacts_expiry_idx ON pel.artifacts (expires_at) WHERE deleted_at IS NULL;

REVOKE ALL ON pel.artifacts FROM PUBLIC;
GRANT SELECT, INSERT ON pel.artifacts TO pel_app;
GRANT UPDATE (deleted_at) ON pel.artifacts TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.artifacts;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
