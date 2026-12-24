"""Workspace conversations (W2, ADR-0036): projects, conversations, messages and memory.

Each row belongs to one person (tenant and user) and is read and written only for that person by
the gateway (``pel_app``), after the workspace's sign-in, CSRF and Origin checks.

What is stored: titles and project names the person typed, the text of their own messages, and
memory items they saved themselves. An assistant message stores **no content**: only the job it
refers to and the tool that made it. Its content is fetched through ``get_job_result`` each time
it is shown, so it leaves only under the live grant and while every tool in it is still permitted
(ADR-0032), exactly as over MCP.
"""

from __future__ import annotations

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.workspace_projects (
    id          uuid PRIMARY KEY,
    tenant_id   text NOT NULL,
    user_id     text NOT NULL REFERENCES pel.users (id) ON DELETE CASCADE,
    name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    created_at  timestamptz NOT NULL,
    updated_at  timestamptz NOT NULL
);
CREATE INDEX workspace_projects_owner ON pel.workspace_projects (tenant_id, user_id);

CREATE TABLE pel.workspace_conversations (
    id          uuid PRIMARY KEY,
    tenant_id   text NOT NULL,
    user_id     text NOT NULL REFERENCES pel.users (id) ON DELETE CASCADE,
    project_id  uuid REFERENCES pel.workspace_projects (id) ON DELETE SET NULL,
    title       text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    created_at  timestamptz NOT NULL,
    updated_at  timestamptz NOT NULL
);
CREATE INDEX workspace_conversations_owner
    ON pel.workspace_conversations (tenant_id, user_id, updated_at DESC);

CREATE TABLE pel.workspace_messages (
    id              uuid PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES pel.workspace_conversations (id) ON DELETE CASCADE,
    tenant_id       text NOT NULL,
    user_id         text NOT NULL,
    seq             integer NOT NULL CHECK (seq >= 0),
    role            text NOT NULL CHECK (role IN ('user', 'assistant')),
    mode            text NOT NULL CHECK (mode IN ('auto', 'text')),
    body            text CHECK (body IS NULL OR char_length(body) <= 8000),
    job_id          text CHECK (job_id IS NULL OR job_id ~ '^job-[0-9a-f]{32}$'),
    tool            text CHECK (tool IS NULL OR tool IN ('ask', 'generate_text')),
    reply_to        uuid REFERENCES pel.workspace_messages (id) ON DELETE CASCADE,
    client_key      text CHECK (client_key IS NULL OR client_key ~ '^[A-Za-z0-9_-]{8,64}$'),
    created_at      timestamptz NOT NULL,
    UNIQUE (conversation_id, seq),
    UNIQUE (conversation_id, client_key),
    -- a person's message has text and no job; an assistant message has a job and no text
    CHECK ((role = 'user' AND body IS NOT NULL AND job_id IS NULL AND tool IS NULL)
        OR (role = 'assistant' AND body IS NULL AND job_id IS NOT NULL AND tool IS NOT NULL
            AND reply_to IS NOT NULL))
);

CREATE TABLE pel.workspace_memory (
    id          uuid PRIMARY KEY,
    tenant_id   text NOT NULL,
    user_id     text NOT NULL REFERENCES pel.users (id) ON DELETE CASCADE,
    body        text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 300),
    created_at  timestamptz NOT NULL
);
CREATE INDEX workspace_memory_owner ON pel.workspace_memory (tenant_id, user_id);

ALTER TABLE pel.user_preferences
    ADD COLUMN memory_enabled boolean NOT NULL DEFAULT false;

REVOKE ALL ON pel.workspace_projects, pel.workspace_conversations, pel.workspace_messages,
    pel.workspace_memory FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON pel.workspace_projects, pel.workspace_conversations,
    pel.workspace_messages, pel.workspace_memory TO pel_app;
"""

DOWNGRADE = r"""
ALTER TABLE pel.user_preferences DROP COLUMN memory_enabled;
DROP TABLE pel.workspace_memory;
DROP TABLE pel.workspace_messages;
DROP TABLE pel.workspace_conversations;
DROP TABLE pel.workspace_projects;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
