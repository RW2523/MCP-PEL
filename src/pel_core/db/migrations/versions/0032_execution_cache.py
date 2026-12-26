"""D1: policy-scoped execution cache (ADR-0041, owner decision 2026-12-26).

A finished job's ``cache_key`` binds its result to the same tenant, person, agent, grant, roles,
purpose, policy, models and data. A later identical request with the same key, within the
capability's reviewed reuse window, gets a new job that is already finished with that result;
the result still leaves only through ``get_job_result`` and its checks.

Revision ID: 0032
Revises: 0031
"""

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE pel.jobs ADD COLUMN cache_key text
    CHECK (cache_key IS NULL OR cache_key ~ '^[0-9a-f]{64}$');
ALTER TABLE pel.jobs ADD COLUMN reused_from text
    CHECK (reused_from IS NULL OR reused_from ~ '^job-[0-9a-f]{32}$');
CREATE INDEX jobs_cache_idx ON pel.jobs (tenant_id, user_id, capability, cache_key, updated_at)
    WHERE state = 'succeeded' AND cache_key IS NOT NULL;
"""
DOWNGRADE = """
DROP INDEX IF EXISTS pel.jobs_cache_idx;
ALTER TABLE pel.jobs DROP COLUMN IF EXISTS reused_from;
ALTER TABLE pel.jobs DROP COLUMN IF EXISTS cache_key;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
