"""Knowledge graph (W3, ADR-0037): one graph per indexed document, in PostgreSQL.

Entities and relations extracted from a document's chunks by the local model, each with its
provenance (document and chunk). Who may see them is who may see the document, decided by the
document registry at every query; the rows go with their document. Written by the gateway's job
worker (``pel_app``) in one transaction at the end of a ``build_knowledge_graph`` job.
"""

from __future__ import annotations

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

KINDS = (
    "'person', 'organization', 'place', 'product', 'concept', 'event', 'date', 'amount', 'other'"
)

UPGRADE = rf"""
CREATE TABLE pel.kg_graphs (
    document_id text PRIMARY KEY REFERENCES pel.documents (id) ON DELETE CASCADE,
    tenant_id   text NOT NULL,
    model       text NOT NULL,
    chunks_read integer NOT NULL CHECK (chunks_read >= 0),
    chunks_total integer NOT NULL CHECK (chunks_total >= chunks_read),
    entities    integer NOT NULL CHECK (entities >= 0),
    relations   integer NOT NULL CHECK (relations >= 0),
    built_at    timestamptz NOT NULL
);

CREATE TABLE pel.kg_entities (
    id          text PRIMARY KEY CHECK (id ~ '^ent-[0-9a-f]{{32}}$'),
    document_id text NOT NULL REFERENCES pel.kg_graphs (document_id) ON DELETE CASCADE,
    tenant_id   text NOT NULL,
    name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    name_key    text NOT NULL CHECK (char_length(name_key) BETWEEN 1 AND 120),
    kind        text NOT NULL CHECK (kind IN ({KINDS})),
    mentions    integer NOT NULL CHECK (mentions >= 1),
    UNIQUE (document_id, name_key, kind)
);
CREATE INDEX kg_entities_key ON pel.kg_entities (tenant_id, name_key);

CREATE TABLE pel.kg_relations (
    id          bigserial PRIMARY KEY,
    document_id text NOT NULL REFERENCES pel.kg_graphs (document_id) ON DELETE CASCADE,
    tenant_id   text NOT NULL,
    subject_id  text NOT NULL REFERENCES pel.kg_entities (id) ON DELETE CASCADE,
    predicate   text NOT NULL CHECK (predicate ~ '^[a-z][a-z0-9]*( [a-z0-9]+){{0,3}}$'
                                     AND char_length(predicate) <= 60),
    object_id   text NOT NULL REFERENCES pel.kg_entities (id) ON DELETE CASCADE,
    chunk       integer NOT NULL CHECK (chunk >= 0),
    UNIQUE (document_id, subject_id, predicate, object_id, chunk)
);
CREATE INDEX kg_relations_subject ON pel.kg_relations (subject_id);
CREATE INDEX kg_relations_object ON pel.kg_relations (object_id);

REVOKE ALL ON pel.kg_graphs, pel.kg_entities, pel.kg_relations FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON pel.kg_graphs, pel.kg_entities, pel.kg_relations
    TO pel_app;
GRANT USAGE ON SEQUENCE pel.kg_relations_id_seq TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.kg_relations;
DROP TABLE pel.kg_entities;
DROP TABLE pel.kg_graphs;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
