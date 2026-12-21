"""P5.3 document registry for search. PostgreSQL is the authority on who may see a document;
the vector store only holds chunks and embeddings and is always filtered by what this table
allows. ``pel_app`` may register documents and mark them deleted, never remove rows.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.documents (
    id               text PRIMARY KEY CHECK (id ~ '^doc-[0-9a-f]{32}$'),
    tenant_id        text NOT NULL REFERENCES pel.tenants (id),
    user_id          text NOT NULL REFERENCES pel.users (id),
    agent_id         text,
    artifact_id      text NOT NULL REFERENCES pel.artifacts (id),
    label            text NOT NULL CHECK (label IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    shared_roles     text[] NOT NULL DEFAULT '{}',
    chunk_count      integer NOT NULL DEFAULT 0 CHECK (chunk_count >= 0),
    embedding_model  text NOT NULL,
    created_at       timestamptz NOT NULL,
    deleted_at       timestamptz
);
CREATE INDEX documents_tenant_idx ON pel.documents (tenant_id) WHERE deleted_at IS NULL;

REVOKE ALL ON pel.documents FROM PUBLIC;
GRANT SELECT, INSERT ON pel.documents TO pel_app;
GRANT UPDATE (chunk_count, deleted_at) ON pel.documents TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.documents;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
