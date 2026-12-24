"""F1: PDF, Word and Excel files may be stored as private artifacts (ADR-0033).

Each is checked structurally when stored (``pel_core.media.office``) and read only inside a
confined step (``pel_core.sandbox.document_extract``), never by the gateway.

Revision ID: 0026
Revises: 0025
"""

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BEFORE = f"'application/json', 'text/plain', 'image/png', '{PPTX}'"
UPGRADE = f"""
ALTER TABLE pel.artifacts DROP CONSTRAINT IF EXISTS artifacts_media_type_check;
ALTER TABLE pel.artifacts ADD CONSTRAINT artifacts_media_type_check
    CHECK (media_type IN ({BEFORE}, 'application/pdf', '{DOCX}', '{XLSX}'));
"""
DOWNGRADE = f"""
DELETE FROM pel.artifacts WHERE media_type NOT IN ({BEFORE});
ALTER TABLE pel.artifacts DROP CONSTRAINT IF EXISTS artifacts_media_type_check;
ALTER TABLE pel.artifacts ADD CONSTRAINT artifacts_media_type_check
    CHECK (media_type IN ({BEFORE}));
"""  # noqa: S608 - fixed constants, no input


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
