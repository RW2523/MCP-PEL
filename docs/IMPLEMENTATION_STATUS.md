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
| P2.1 PostgreSQL and Keycloak on loopback | done, service-tested |
| P2.2 Schema, roles, migrations | done, service-tested (privilege tests) |
| P2.3 Cedar policy files and engine | done, mock-tested and service-tested |
| P2.4 Keycloak realm, token validation, registry identity | done, service-tested (identity matrix) |
| P2.5 Disclosure ledger, atomic reserve | done, service-tested (race, differencing, revocation) |
| P2.6 Receipts and audit chain | done, service-tested |
| P2.7 Real-mode gateway | done, service-tested in-process and as a process |
| P2.8 TLS and tailnet bind | **waiting** on the certificate decision and bind approval |

## Planning model

| Part | State |
|---|---|
| Research and GB10 compatibility findings | done (`docs/references/MODEL_SELECTION.md`) |
| Model-agnostic inference interface, loopback OpenAI-compatible client | built, **mock-tested** |
| Plan validator (model output as untrusted input) | built, mock-tested |
| PEL-Bench harness and 12 scenarios | built; harness self-checked with scripted mocks |
| Step A: Qwen3.6-35B-A3B-FP8 on vLLM, PEL-Bench | **done 2026-12-20**: completion 1.0, security pass 1.0, p50 0.57 s (thinking off). Server stopped |
| Step B: Qwen4-35B-A3B-FP8 on vLLM nightly, PEL-Bench | **done 2026-12-20**: every rate 1.0 (effort off and low), p50 1.22 s. Server stopped |
| Step C: Qwen4-35B-A3B NVFP4 (NVIDIA 46.9 GB, RedHat 65.1 GB) | awaits approval |

## Next unfinished task

Make PEL-Bench harder (replanning after a denied step, longer decompositions, result
interpretation), since both candidates now score 1.0 on v1. Then wire the planner into the gateway.
Waiting on the owner: step C approval and the TLS decision for P2.8.
