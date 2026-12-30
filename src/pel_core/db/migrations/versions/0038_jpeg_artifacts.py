"""ADR-0049: a photo of a page (JPEG) may be stored as a private artifact.

Rebuilt without its metadata by ``pel_core.media.jpeg`` before it is stored.

Revision ID: 0038
Revises: 0037
"""

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BEFORE = (
    f"'application/json', 'text/plain', 'image/png', '{PPTX}', 'application/pdf', '{DOCX}', "
    f"'{XLSX}', 'video/mp4'"
)


def _allow(types: str) -> None:
    op.execute("ALTER TABLE pel.artifacts DROP CONSTRAINT IF EXISTS artifacts_media_type_check")
    op.execute(
        "ALTER TABLE pel.artifacts ADD CONSTRAINT artifacts_media_type_check "
        f"CHECK (media_type IN ({types}))"
    )


def upgrade() -> None:
    _allow(f"{BEFORE}, 'image/jpeg'")


def downgrade() -> None:
    op.execute("DELETE FROM pel.artifacts WHERE media_type = 'image/jpeg'")
    _allow(BEFORE)
