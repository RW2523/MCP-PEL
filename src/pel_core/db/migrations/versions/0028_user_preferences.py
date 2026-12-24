"""Workspace preferences (W1, ADR-0035): one row per person, closed columns, no free text.

Written by the gateway (``pel_app``) for the person signed in to the workspace, after its CSRF
and Origin checks; read back only for that person. Nothing here is private data or a secret.
"""

from __future__ import annotations

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.user_preferences (
    tenant_id       text NOT NULL,
    user_id         text NOT NULL,
    theme           text NOT NULL DEFAULT 'system' CHECK (theme IN ('system', 'light', 'dark')),
    text_preference text NOT NULL DEFAULT 'quality' CHECK (text_preference IN ('quality', 'speed')),
    reduce_motion   boolean NOT NULL DEFAULT false,
    updated_at      timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, user_id),
    FOREIGN KEY (user_id) REFERENCES pel.users (id) ON DELETE CASCADE
);

REVOKE ALL ON pel.user_preferences FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON pel.user_preferences TO pel_app;
"""

DOWNGRADE = r"""
DROP TABLE pel.user_preferences;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
