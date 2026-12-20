# ADR-0006: Storage and durable job queue

Status: Accepted for P2 (PostgreSQL image download approved by the owner on 2026-12-20).
Jobs follow in P3.

## Context

Grants, policies, the disclosure ledger, receipts, audit events, jobs, leases and reservations
need transactions. Budget checks and releases must be atomic. PostgreSQL is not installed on this
Spark; nothing else is either (no Redis, no queue).

## Proposed decision

- PostgreSQL in a pinned arm64 container on a private container network, with a named volume owned
  by this project. Schema managed by Alembic migrations.
- The durable job queue lives in PostgreSQL (row claim with a lease and heartbeat). No Redis or
  separate queue until a measurement shows it is needed.
- Query templates over protected data run under a separate read-only database role scoped to the
  tenant. The application's own role cannot read protected tables directly.
- Secrets are not stored as plaintext columns.
- P1 only: the synthetic dataset is held in an in-memory SQLite database created at start-up,
  because P1 has no persistent state. This is test mode only.

## As built in P1 (test mode only)

`SyntheticFinanceStore` loads the synthetic dataset into an in-memory SQLite database, switches it
to `query_only`, and exposes one method that runs one constant SQL statement with two bound
values. It refuses to load unless `PEL_MODE=test` and `PEL_ENABLE_MOCK_ADAPTERS=true`. Nothing is
written to disk.

## As built in P2

PostgreSQL 18.7 on `127.0.0.1:54329`, run as the host user so the mode-600 password files stay
private. Roles: `pel_owner` (owns everything), `pel_migrator` (migrations, fixtures, operator
commands), `pel_app` (registry read; append-only ledger, receipts and audit; no finance access),
`pel_query` (EXECUTE on `finance.salary_cohort` only). Revocation and release exclude each other
with a per-grant advisory lock; releases on one tenant, resource and field are serialized with a
scope lock.

## Consequences

One database is a single point of failure for the control plane; backup and restore drills are
part of P9. Pulling the image needs operator approval.
