"""Tools in the chat (ADR-0060): the ``assistant`` mode.

An assistant row may now name any tool, and keeps the inputs of the run the person made or
confirmed (so they can run it again). It still stores **no result**: a job's result is fetched
through ``get_job_result`` each time, and the answer of a tool that answers at once is shown once
and not kept (``job_id`` is then empty).
"""

from __future__ import annotations

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

UPGRADE = r"""
ALTER TABLE pel.workspace_messages
    DROP CONSTRAINT workspace_messages_mode_check,
    DROP CONSTRAINT workspace_messages_tool_check,
    DROP CONSTRAINT workspace_messages_check,
    ADD COLUMN arguments jsonb,
    ADD CONSTRAINT workspace_messages_mode_check CHECK (mode IN ('auto', 'text', 'assistant')),
    ADD CONSTRAINT workspace_messages_tool_check
        CHECK (tool IS NULL OR tool ~ '^[a-z][a-z0-9_]{1,63}$'),
    ADD CONSTRAINT workspace_messages_arguments_check
        CHECK (arguments IS NULL OR (role = 'assistant' AND mode = 'assistant'
            AND jsonb_typeof(arguments) = 'object' AND octet_length(arguments::text) <= 32000)),
    ADD CONSTRAINT workspace_messages_check CHECK (
        (role = 'user' AND body IS NOT NULL AND job_id IS NULL AND tool IS NULL)
        OR (role = 'assistant' AND body IS NULL AND tool IS NOT NULL AND reply_to IS NOT NULL
            AND (job_id IS NOT NULL OR arguments IS NOT NULL)));
"""

DOWNGRADE = r"""
DELETE FROM pel.workspace_messages WHERE mode = 'assistant';
ALTER TABLE pel.workspace_messages
    DROP CONSTRAINT workspace_messages_mode_check,
    DROP CONSTRAINT workspace_messages_tool_check,
    DROP CONSTRAINT workspace_messages_check,
    DROP COLUMN arguments,
    ADD CONSTRAINT workspace_messages_mode_check CHECK (mode IN ('auto', 'text')),
    ADD CONSTRAINT workspace_messages_tool_check
        CHECK (tool IS NULL OR tool IN ('ask', 'generate_text')),
    ADD CONSTRAINT workspace_messages_check CHECK (
        (role = 'user' AND body IS NOT NULL AND job_id IS NULL AND tool IS NULL)
        OR (role = 'assistant' AND body IS NULL AND job_id IS NOT NULL AND tool IS NOT NULL
            AND reply_to IS NOT NULL));
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
