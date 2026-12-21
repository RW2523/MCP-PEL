"""P8: the console appends its own actions to the audit chain (append-only).

An operator's decision on an approval, and every refused console action, is recorded in the same
hash-chained audit log as the gateway's. The role may insert, never update or delete, and the
chain's advisory lock serializes it with the gateway.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

UPGRADE = r"""
GRANT INSERT ON pel.audit_events TO pel_console;
GRANT USAGE ON SEQUENCE pel.audit_events_seq_seq TO pel_console;
"""

DOWNGRADE = r"""
REVOKE USAGE ON SEQUENCE pel.audit_events_seq_seq FROM pel_console;
REVOKE INSERT ON pel.audit_events FROM pel_console;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
