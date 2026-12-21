"""Stabilization R31: the operator console may revoke grants and devices, nothing more.

Revocation only takes access away, so it fits the console's admin authority. The role may set the
``revoked_at`` column of grants and clients and nothing else: it still cannot create grants,
enrol devices, change roles or read any data. Issuing grants stays an operator command
(``pelctl``) until the owner decides who may issue them.

Revision ID: 0013
Revises: 0012
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

UPGRADE = r"""
GRANT UPDATE (revoked_at) ON pel.grants TO pel_console;
GRANT UPDATE (revoked_at) ON pel.clients TO pel_console;
"""

DOWNGRADE = r"""
REVOKE UPDATE (revoked_at) ON pel.clients FROM pel_console;
REVOKE UPDATE (revoked_at) ON pel.grants FROM pel_console;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
