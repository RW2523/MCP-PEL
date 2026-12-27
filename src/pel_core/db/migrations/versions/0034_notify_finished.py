"""W5: the person's choice to be told on an open workspace page when a job finishes; off by
default, never with content (ADR-0044).

Revision ID: 0034
Revises: 0033
"""

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE pel.user_preferences ADD COLUMN notify_finished boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE pel.user_preferences DROP COLUMN notify_finished")
