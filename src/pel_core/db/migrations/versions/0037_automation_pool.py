"""NOCA step N1 (ADR-0048): the ``automation`` worker pool.

Revision ID: 0037
Revises: 0036
"""

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None

_POOLS = (
    "'llm', 'embeddings', 'ocr', 'vision', 'audio', 'video', 'analytics', 'training', 'agent', "
    "'simulation', 'cpu'"
)


def upgrade() -> None:
    op.execute("ALTER TABLE pel.jobs DROP CONSTRAINT jobs_pool_check")
    op.execute(
        f"ALTER TABLE pel.jobs ADD CONSTRAINT jobs_pool_check "
        f"CHECK (pool IN ({_POOLS}, 'automation'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM pel.jobs WHERE pool = 'automation'")
    op.execute("ALTER TABLE pel.jobs DROP CONSTRAINT jobs_pool_check")
    op.execute(f"ALTER TABLE pel.jobs ADD CONSTRAINT jobs_pool_check CHECK (pool IN ({_POOLS}))")
