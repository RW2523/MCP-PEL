"""A1 speech (ADR-0050): WAV recordings as private artifacts, and the ``voice`` worker pool.

Revision ID: 0039
Revises: 0038
"""

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TYPES = (
    f"'application/json', 'text/plain', 'image/png', '{PPTX}', 'application/pdf', '{DOCX}', "
    f"'{XLSX}', 'video/mp4', 'image/jpeg'"
)
POOLS = (
    "'llm', 'embeddings', 'ocr', 'vision', 'audio', 'video', 'analytics', 'training', 'agent', "
    "'simulation', 'cpu', 'automation'"
)


def _allow(types: str, pools: str) -> None:
    op.execute("ALTER TABLE pel.artifacts DROP CONSTRAINT IF EXISTS artifacts_media_type_check")
    op.execute(
        "ALTER TABLE pel.artifacts ADD CONSTRAINT artifacts_media_type_check "
        f"CHECK (media_type IN ({types}))"
    )
    op.execute("ALTER TABLE pel.jobs DROP CONSTRAINT jobs_pool_check")
    op.execute(f"ALTER TABLE pel.jobs ADD CONSTRAINT jobs_pool_check CHECK (pool IN ({pools}))")


def upgrade() -> None:
    _allow(f"{TYPES}, 'audio/wav'", f"{POOLS}, 'voice'")


def downgrade() -> None:
    op.execute("DELETE FROM pel.artifacts WHERE media_type = 'audio/wav'")
    op.execute("DELETE FROM pel.jobs WHERE pool = 'voice'")
    _allow(TYPES, POOLS)
