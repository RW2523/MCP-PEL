"""E5a: presentations (.pptx) may be stored as private artifacts, for review (ADR-0025).

The artifact store accepted JSON, text and PNG. A PowerPoint file is a zip of XML: it is checked
as a zip when stored (entries, sizes, ratios, names, no encryption) and parsed only inside the
confined sandbox, never by the gateway (``pel_core.presentations``).

Revision ID: 0018
Revises: 0017
"""

from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
UPGRADE = f"""
ALTER TABLE pel.artifacts DROP CONSTRAINT IF EXISTS artifacts_media_type_check;
ALTER TABLE pel.artifacts ADD CONSTRAINT artifacts_media_type_check
    CHECK (media_type IN ('application/json', 'text/plain', 'image/png', '{PPTX}'));
"""
DOWNGRADE = """
DELETE FROM pel.artifacts WHERE media_type NOT IN ('application/json', 'text/plain', 'image/png')
    AND deleted_at IS NOT NULL;
ALTER TABLE pel.artifacts DROP CONSTRAINT IF EXISTS artifacts_media_type_check;
ALTER TABLE pel.artifacts ADD CONSTRAINT artifacts_media_type_check
    CHECK (media_type IN ('application/json', 'text/plain', 'image/png'));
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
