"""E2 worker pools on the existing job queue (ADR-0021).

- ``jobs.pool`` and ``jobs.priority`` are stamped at submit from the reviewed pool file; no caller
  chooses them. Existing rows get their pool from the same mapping as the shipped file.
- ``jobs.checkpoint``: a small JSON checkpoint a long job may save while it holds the lease,
  erased with the payload at retention.
- Indexes: claiming within a pool, and counting a pool's running jobs for its cap.

Revision ID: 0015
Revises: 0014
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

UPGRADE = r"""
ALTER TABLE pel.jobs
    ADD COLUMN pool text NOT NULL DEFAULT 'cpu' CHECK (pool IN ('llm', 'embeddings', 'ocr',
        'vision', 'audio', 'video', 'analytics', 'training', 'agent', 'simulation', 'cpu')),
    ADD COLUMN priority smallint NOT NULL DEFAULT 5 CHECK (priority BETWEEN 0 AND 9),
    ADD COLUMN checkpoint jsonb
        CHECK (checkpoint IS NULL OR octet_length(checkpoint::text) <= 65536);
UPDATE pel.jobs SET pool = CASE capability
    WHEN 'ask' THEN 'llm' WHEN 'generate_text' THEN 'llm' WHEN 'answer_from_documents' THEN 'llm'
    WHEN 'search_documents' THEN 'embeddings' WHEN 'index_document' THEN 'embeddings'
    WHEN 'analyze_image' THEN 'vision' WHEN 'generate_image' THEN 'vision'
    WHEN 'run_agent' THEN 'agent' WHEN 'run_workflow' THEN 'analytics'
    ELSE 'cpu' END;
CREATE INDEX jobs_pool_claim_idx ON pel.jobs (pool, state, not_before);
CREATE INDEX jobs_pool_running_idx ON pel.jobs (pool)
    WHERE state IN ('running', 'cancel_requested');
GRANT SELECT (pool, priority) ON pel.jobs TO pel_console;
"""

DOWNGRADE = r"""
REVOKE SELECT (pool, priority) ON pel.jobs FROM pel_console;
DROP INDEX pel.jobs_pool_running_idx;
DROP INDEX pel.jobs_pool_claim_idx;
ALTER TABLE pel.jobs DROP COLUMN checkpoint, DROP COLUMN priority, DROP COLUMN pool;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
