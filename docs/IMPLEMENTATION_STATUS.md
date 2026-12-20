# Implementation status

Progress and the next task. Evidence (commands, results, adapter labels) is in `docs/STATUS.md`;
the plan is `docs/PHASE_PLAN.md`.

Labels: **proposed** (designed, not built) · **mock-tested** (built and tested without real
hardware or real services) · **service-tested** (tested against the real local PostgreSQL and
Keycloak) · **device-verified** (tested on this Spark's GPU or real application).

## Phases

| Phase | State |
|---|---|
| P0 Foundation | done |
| P1 Synthetic vertical slice | done except A12 (manual Mac test, not run) |
| P2 Identity, policy, ledger, receipts | **in progress** |
| P3–P9 | proposed |

## P2 slices

| Slice | State |
|---|---|
| P2.1 PostgreSQL and Keycloak on loopback | done; both healthy on `127.0.0.1` |
| P2.2 Schema, roles, migrations | migration applies, rolls back and re-applies; privilege tests pending |
| P2.3 Cedar policy files and engine | built; decision tests pending |
| P2.4 Keycloak realm, token validation, registry identity | realm built; validator and resolver written; tests pending |
| P2.5 Disclosure ledger, atomic reserve | written; tests pending |
| P2.6 Receipts and audit chain | written; tests pending |
| P2.7 Real-mode gateway | wired; end-to-end tests pending |
| P2.8 TLS and tailnet bind | waiting on a certificate decision and bind approval |

## Next unfinished task

Registry seeding and `pelctl` (receipt key, synthetic data load, revoke, verify), then the P2
negative-test matrix, first against memory and then against the real services.
