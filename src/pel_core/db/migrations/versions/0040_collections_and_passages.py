"""Document collections (ADR-0054) and the passage index for keyword search (ADR-0055).

A collection is one person's named group of documents and grants nothing. A passage is a chunk of an
indexed document, the same text that the vector store holds; its rows go when the document's text
does. Documents indexed before this migration get their passages from the vector store the first
time they are searched.

Revision ID: 0040
Revises: 0039
"""

from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.collections (
    id         text PRIMARY KEY CHECK (id ~ '^col-[0-9a-f]{32}$'),
    tenant_id  text NOT NULL,
    user_id    text NOT NULL,
    agent_id   text,
    name       text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE UNIQUE INDEX collections_name
    ON pel.collections (tenant_id, user_id, coalesce(agent_id, ''), lower(name));

CREATE TABLE pel.collection_documents (
    collection_id text NOT NULL REFERENCES pel.collections (id) ON DELETE CASCADE,
    document_id   text NOT NULL REFERENCES pel.documents (id) ON DELETE CASCADE,
    added_at      timestamptz NOT NULL,
    PRIMARY KEY (collection_id, document_id)
);

CREATE TABLE pel.document_passages (
    document_id text NOT NULL REFERENCES pel.documents (id) ON DELETE CASCADE,
    tenant_id   text NOT NULL,
    chunk       integer NOT NULL CHECK (chunk >= 0),
    body        text NOT NULL CHECK (char_length(body) <= 2000),
    search      tsvector GENERATED ALWAYS AS (to_tsvector('english', body)) STORED,
    PRIMARY KEY (document_id, chunk)
);
CREATE INDEX document_passages_search ON pel.document_passages USING gin (search);

REVOKE ALL ON pel.collections, pel.collection_documents, pel.document_passages FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON pel.collections, pel.collection_documents TO pel_app;
GRANT SELECT, INSERT, DELETE ON pel.document_passages TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.document_passages;
DROP TABLE pel.collection_documents;
DROP TABLE pel.collections;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
