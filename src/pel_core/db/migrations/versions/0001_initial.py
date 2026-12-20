"""P2 initial schema: registry, policy versions, disclosure ledger, receipts, audit, finance.

The privileges in this migration are part of the security design (ADR-0006):

- ``pel_app`` reads the registry and appends to the ledger, receipts and audit log. It cannot
  change the registry, cannot update or delete a ledger, receipt or audit row, and has no access
  to the ``finance`` schema at all.
- ``pel_query`` can execute ``finance.salary_cohort`` and nothing else. It cannot select from any
  table, so it cannot read an individual record even with arbitrary SQL.
- ``finance.salary_cohort`` is SECURITY DEFINER with a fixed search_path and returns only a count,
  a sum and opaque row keys.

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE SCHEMA IF NOT EXISTS pel AUTHORIZATION pel_owner;
CREATE SCHEMA finance AUTHORIZATION pel_owner;
REVOKE ALL ON SCHEMA pel, finance FROM PUBLIC;

-- ------------------------------------------------------------------ registry
CREATE TABLE pel.tenants (
    id          text PRIMARY KEY CHECK (id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'),
    active      boolean NOT NULL DEFAULT true
);

CREATE TABLE pel.users (
    id          text PRIMARY KEY CHECK (id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'),
    tenant_id   text NOT NULL REFERENCES pel.tenants (id),
    issuer      text NOT NULL,
    subject     text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('human', 'service')),
    active      boolean NOT NULL DEFAULT true,
    UNIQUE (issuer, subject)
);

CREATE TABLE pel.user_roles (
    user_id     text NOT NULL REFERENCES pel.users (id),
    role        text NOT NULL CHECK (role ~ '^[a-z][a-z0-9_]{0,63}$'),
    PRIMARY KEY (user_id, role)
);

-- An OAuth client registered with the identity provider. A device client is one enrolled
-- machine; an agent client is a service account acting for a sponsoring user.
CREATE TABLE pel.clients (
    client_id         text PRIMARY KEY,
    tenant_id         text NOT NULL REFERENCES pel.tenants (id),
    kind              text NOT NULL CHECK (kind IN ('device', 'agent')),
    device_id         text NOT NULL UNIQUE,
    enrolled          boolean NOT NULL DEFAULT false,
    recipient_profile text NOT NULL
        CHECK (recipient_profile IN ('external_safe', 'managed_viewer', 'local_private')),
    revoked_at        timestamptz
);

CREATE TABLE pel.agents (
    client_id        text PRIMARY KEY REFERENCES pel.clients (client_id),
    agent_id         text NOT NULL UNIQUE,
    service_user_id  text NOT NULL UNIQUE REFERENCES pel.users (id),
    sponsor_user_id  text NOT NULL REFERENCES pel.users (id),
    active           boolean NOT NULL DEFAULT true,
    CHECK (service_user_id <> sponsor_user_id)
);

CREATE TABLE pel.grants (
    id                text PRIMARY KEY,
    user_id           text NOT NULL REFERENCES pel.users (id),
    client_id         text REFERENCES pel.clients (client_id),
    purpose           text NOT NULL CHECK (purpose ~ '^[a-z][a-z0-9_]{0,63}$'),
    issued_at         timestamptz NOT NULL,
    expires_at        timestamptz NOT NULL,
    revoked_at        timestamptz,
    approved_by       text NOT NULL,
    CHECK (expires_at > issued_at)
);
CREATE INDEX grants_user_idx ON pel.grants (user_id, expires_at DESC);

-- ------------------------------------------------------------------ policy
CREATE TABLE pel.policy_versions (
    policy_hash  text PRIMARY KEY CHECK (policy_hash ~ '^[0-9a-f]{64}$'),
    first_seen   timestamptz NOT NULL DEFAULT now(),
    documents    jsonb NOT NULL
);

-- ------------------------------------------------------------------ disclosure
CREATE TABLE pel.release_receipts (
    receipt_id      text PRIMARY KEY,
    issued_at       timestamptz NOT NULL,
    key_id          text NOT NULL,
    body_canonical  text NOT NULL,
    signature       text NOT NULL
);

CREATE TABLE pel.disclosure_events (
    id                bigserial PRIMARY KEY,
    at                timestamptz NOT NULL,
    tenant_id         text NOT NULL,
    user_id           text NOT NULL,
    agent_id          text,
    client_id         text NOT NULL,
    grant_id          text NOT NULL,
    resource_id       text NOT NULL,
    purpose           text NOT NULL,
    recipient_profile text NOT NULL,
    capability        text NOT NULL,
    operation         text NOT NULL,
    field             text NOT NULL,
    cohort_size       integer NOT NULL CHECK (cohort_size >= 0),
    cohort_members    text[] NOT NULL,
    receipt_id        text NOT NULL UNIQUE REFERENCES pel.release_receipts (receipt_id)
);
CREATE INDEX disclosure_scope_idx ON pel.disclosure_events (tenant_id, resource_id, field);
CREATE INDEX disclosure_budget_idx ON pel.disclosure_events (grant_id, user_id, resource_id);

-- ------------------------------------------------------------------ audit
CREATE TABLE pel.audit_events (
    seq             bigserial PRIMARY KEY,
    event_id        text NOT NULL UNIQUE,
    at              timestamptz NOT NULL,
    body_canonical  text NOT NULL,
    prev_hash       text NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    hash            text NOT NULL UNIQUE CHECK (hash ~ '^[0-9a-f]{64}$')
);

-- ------------------------------------------------------------------ finance (synthetic in P2)
CREATE TABLE finance.employees (
    row_key      text PRIMARY KEY,
    tenant_id    text NOT NULL,
    employee_id  text NOT NULL UNIQUE,
    full_name    text NOT NULL,
    department   text NOT NULL,
    salary_usd   integer NOT NULL,
    hire_year    integer NOT NULL
);
CREATE INDEX employees_cohort_idx ON finance.employees (tenant_id, department);

CREATE FUNCTION finance.salary_cohort(p_tenant text, p_department text)
RETURNS TABLE (cohort_size integer, total bigint, members text[])
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT count(e.salary_usd)::integer,
           coalesce(sum(e.salary_usd), 0)::bigint,
           coalesce(array_agg(e.row_key ORDER BY e.row_key), ARRAY[]::text[])
    FROM finance.employees AS e
    WHERE e.tenant_id = p_tenant AND e.department = p_department
$$;

-- ------------------------------------------------------------------ privileges
REVOKE ALL ON ALL TABLES IN SCHEMA pel, finance FROM PUBLIC;
REVOKE ALL ON FUNCTION finance.salary_cohort(text, text) FROM PUBLIC;

GRANT USAGE ON SCHEMA pel TO pel_app;
GRANT SELECT ON pel.tenants, pel.users, pel.user_roles, pel.clients, pel.agents, pel.grants
    TO pel_app;
GRANT SELECT, INSERT ON pel.policy_versions, pel.release_receipts, pel.disclosure_events,
    pel.audit_events TO pel_app;
GRANT USAGE ON SEQUENCE pel.disclosure_events_id_seq, pel.audit_events_seq_seq TO pel_app;

GRANT USAGE ON SCHEMA finance TO pel_query;
GRANT EXECUTE ON FUNCTION finance.salary_cohort(text, text) TO pel_query;
"""

DOWNGRADE = r"""
DROP SCHEMA finance CASCADE;
DROP TABLE pel.audit_events, pel.disclosure_events, pel.release_receipts, pel.policy_versions,
    pel.grants, pel.agents, pel.clients, pel.user_roles, pel.users, pel.tenants;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
