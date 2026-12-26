"""D1 MCP bridge: a downstream tool whose definition no longer matches its reviewed digest is a
security incident (ADR-0043).

Revision ID: 0033
Revises: 0032
"""

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

BEFORE = (
    "'forged_or_expired_grant', 'confinement_failed', 'output_schema_violation', 'egress_refused'"
)
UPGRADE = f"""
ALTER TABLE pel.security_incidents DROP CONSTRAINT IF EXISTS security_incidents_kind_check;
ALTER TABLE pel.security_incidents ADD CONSTRAINT security_incidents_kind_check
    CHECK (kind IN ({BEFORE}, 'bridge_tool_changed'));
"""
DOWNGRADE = f"""
DELETE FROM pel.security_incidents WHERE kind = 'bridge_tool_changed';
ALTER TABLE pel.security_incidents DROP CONSTRAINT IF EXISTS security_incidents_kind_check;
ALTER TABLE pel.security_incidents ADD CONSTRAINT security_incidents_kind_check
    CHECK (kind IN ({BEFORE}));
"""  # noqa: S608 - fixed constants, no input


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
