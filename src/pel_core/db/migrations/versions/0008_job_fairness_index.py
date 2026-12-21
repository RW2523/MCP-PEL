"""P6.2: index for fair claiming and admission counts per owner.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX jobs_owner_recent_idx ON pel.jobs (tenant_id, user_id, updated_at)")


def downgrade() -> None:
    op.execute("DROP INDEX pel.jobs_owner_recent_idx")
