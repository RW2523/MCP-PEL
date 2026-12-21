"""Audit fix: idempotency keys are scoped to the acting agent, not only the user.

Before, (tenant, user, key) was unique, so an agent acting for a user could be handed a job (and
its result) that another agent, or the user directly, had created with the same key. Now the
acting agent is part of the key; NULLS NOT DISTINCT keeps "no agent" as one value.

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE pel.jobs DROP CONSTRAINT jobs_tenant_id_user_id_idempotency_key_key;
        ALTER TABLE pel.jobs ADD CONSTRAINT jobs_owner_idempotency_key_key
            UNIQUE NULLS NOT DISTINCT (tenant_id, user_id, agent_id, idempotency_key);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE pel.jobs DROP CONSTRAINT jobs_owner_idempotency_key_key;
        ALTER TABLE pel.jobs ADD CONSTRAINT jobs_tenant_id_user_id_idempotency_key_key
            UNIQUE (tenant_id, user_id, idempotency_key);
        """
    )
