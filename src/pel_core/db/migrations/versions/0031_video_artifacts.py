"""W3: generated videos may be stored as private artifacts (ADR-0038).

Made only by MCP-PEL's own ComfyUI from a reviewed template, checked by ``pel_core.media.mp4``
before they are stored, and shown only in the managed viewer. ``store_artifact`` still does not
accept video: nobody uploads one.

Revision ID: 0031
Revises: 0030
"""

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BEFORE = (
    f"'application/json', 'text/plain', 'image/png', '{PPTX}', 'application/pdf', '{DOCX}', "
    f"'{XLSX}'"
)
UPGRADE = f"""
ALTER TABLE pel.artifacts DROP CONSTRAINT IF EXISTS artifacts_media_type_check;
ALTER TABLE pel.artifacts ADD CONSTRAINT artifacts_media_type_check
    CHECK (media_type IN ({BEFORE}, 'video/mp4'));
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
