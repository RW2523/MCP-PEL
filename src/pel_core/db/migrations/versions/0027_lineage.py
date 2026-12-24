"""Lineage (F1, ADR-0033): which files, documents and receipts each finished job read or made.

One row per edge, written in the same transaction as the job's success (``PostgresJobStore``):
ids, kinds and the label at that time, never content. The gateway (``pel_app``) adds and reads
rows; the console (``pel_console``) reads them, scoped to its tenant by its own query.
"""

from __future__ import annotations

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.lineage_edges (
    id          bigserial PRIMARY KEY,
    at          timestamptz NOT NULL,
    tenant_id   text NOT NULL,
    job_id      text NOT NULL CHECK (job_id ~ '^job-[0-9a-f]{32}$'),
    capability  text NOT NULL CHECK (capability ~ '^[a-z][a-z0-9_]{0,63}$'),
    direction   text NOT NULL CHECK (direction IN ('input', 'output')),
    node_kind   text NOT NULL CHECK (node_kind IN ('artifact', 'document', 'receipt')),
    node_id     text NOT NULL CHECK (node_id ~ '^(art|doc|rcpt)-[0-9a-f]{32}$'),
    label       text CHECK (label IN ('L0', 'L1', 'L2', 'L3', 'L4')),
    UNIQUE (job_id, direction, node_id)
);
CREATE INDEX lineage_by_node ON pel.lineage_edges (node_id);
CREATE INDEX lineage_by_job ON pel.lineage_edges (job_id);

REVOKE ALL ON pel.lineage_edges FROM PUBLIC;
GRANT SELECT, INSERT ON pel.lineage_edges TO pel_app;
GRANT USAGE ON SEQUENCE pel.lineage_edges_id_seq TO pel_app;
GRANT SELECT ON pel.lineage_edges TO pel_console;
"""

DOWNGRADE = r"""
DROP TABLE pel.lineage_edges;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
