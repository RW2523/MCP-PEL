"""Access requests (F1, ADR-0033): a person asks for a purpose grant; only the owner decides.

The gateway (``pel_app``) may add a request and read requests, nothing else: it cannot approve,
deny or change one. Decisions are made with the owner's ``pelctl`` (``pel_migrator``), which
issues the grant through the same path as ``pelctl issue-grant`` (owner decision R31). The
console (``pel_console``) may only read them. A request grants nothing by itself.
"""

from __future__ import annotations

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE TABLE pel.access_requests (
    id            text PRIMARY KEY CHECK (id ~ '^areq-[0-9a-f]{32}$'),
    tenant_id     text NOT NULL REFERENCES pel.tenants (id),
    user_id       text NOT NULL REFERENCES pel.users (id),
    client_id     text NOT NULL,
    purpose       text NOT NULL CHECK (purpose ~ '^[a-z][a-z0-9_]{0,63}$'),
    minutes       integer NOT NULL CHECK (minutes BETWEEN 1 AND 1440),
    reason        text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 300
                                       AND reason !~ '[[:cntrl:]]'),
    requested_at  timestamptz NOT NULL,
    expires_at    timestamptz NOT NULL,
    status        text NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'approved', 'denied')),
    decided_at    timestamptz,
    decided_by    text CHECK (decided_by ~ '^pelctl:[^[:cntrl:]]{1,64}$'),
    grant_id      text REFERENCES pel.grants (id),
    CHECK (expires_at > requested_at),
    CHECK ((status = 'pending') = (decided_at IS NULL)),
    CHECK ((status = 'approved') = (grant_id IS NOT NULL))
);
CREATE INDEX access_requests_by_user ON pel.access_requests (user_id, requested_at DESC);
CREATE INDEX access_requests_pending ON pel.access_requests (requested_at) WHERE status = 'pending';

REVOKE ALL ON pel.access_requests FROM PUBLIC;
GRANT SELECT ON pel.access_requests TO pel_app;
GRANT INSERT (id, tenant_id, user_id, client_id, purpose, minutes, reason, requested_at,
              expires_at) ON pel.access_requests TO pel_app;
GRANT SELECT ON pel.access_requests TO pel_console;
"""

DOWNGRADE = r"""
DROP TABLE pel.access_requests;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
