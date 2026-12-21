"""P8 operator console: what the ``pel_console`` role may read and write.

The console process holds admin authority only, so this role gets no data authority:
- the identity registry, read-only (to resolve the signed-in operator, as the gateway does);
- job metadata by column: never ``request``, ``result``, idempotency keys or digests;
- application state and events, reservations and the audit chain (metadata only), read-only;
- approvals: read, and write only the decision columns of a pending request.
It has nothing on the finance schema, the ledger, receipts or artifacts. The role is created by the
init script (new installs) or ``tools/stack_roles.py`` (existing ones); this migration fails clearly
if it is missing.

Revision ID: 0010
Revises: 0009
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

UPGRADE = r"""
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pel_console') THEN
    RAISE EXCEPTION 'role pel_console is missing: run tools/stack_roles.py first';
  END IF;
END $$;
GRANT USAGE ON SCHEMA pel TO pel_console;
GRANT SELECT ON pel.tenants, pel.users, pel.user_roles, pel.clients, pel.agents, pel.grants,
    pel.policy_versions TO pel_console;
GRANT SELECT (id, tenant_id, user_id, agent_id, client_id, capability, state, attempts,
    max_attempts, not_before, deadline, created_at, updated_at, error_code, purged_at)
    ON pel.jobs TO pel_console;
GRANT SELECT ON pel.app_instances, pel.app_events, pel.reservations, pel.audit_events
    TO pel_console;
GRANT SELECT ON pel.approvals TO pel_console;
GRANT UPDATE (decision, decided_by, decided_at) ON pel.approvals TO pel_console;
"""

DOWNGRADE = r"""
REVOKE ALL ON pel.approvals, pel.app_instances, pel.app_events, pel.reservations,
    pel.audit_events, pel.jobs, pel.tenants, pel.users, pel.user_roles, pel.clients, pel.agents,
    pel.grants, pel.policy_versions FROM pel_console;
REVOKE USAGE ON SCHEMA pel FROM pel_console;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
