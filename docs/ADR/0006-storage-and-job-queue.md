# ADR-0006: Storage and durable job queue

Status: Proposed — implemented in P2 (metadata) and P3 (jobs)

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

## Consequences

One database is a single point of failure for the control plane; backup and restore drills are
part of P9. Pulling the image needs operator approval.
