# Status

Last updated 2026-12-20, end of P1 (automated part). This file records what exists and what has actually been run.
"Verified" always names the machine and the command.

## Phases

| Phase | Scope | State |
|---|---|---|
| P0 | Repository, decisions, schemas, fixtures, CI | **Complete** on the DGX Spark; see verification below |
| P1 | Mac MCP client → Spark gateway → synthetic aggregate, allow and deny | **Automated part complete** on the DGX Spark (A1–A11). The manual Mac test (A12) has not been run |
| P2 | Real identity, policy, release contracts, ledger, receipts | Not started — **stopped here for review**; needs decisions D2, D3, D4 |
| P3 | Registry, mock lifecycle, durable jobs, artifacts, cancellation | Not started |
| P4 | Ollama and vLLM adapters, hardware smoke tests | Not started — needs decision D6 |
| P5 | ComfyUI template, local VLM, RAG | Not started — needs decision D7 |
| P6 | Bounded DAG, PCAD, scheduling, benchmarks | Not started |
| P7 | Training, quantization, agent workers | Not started |
| P8 | Operator console, approvals, managed viewer | Not started |
| P9 | Hardening, Spark verification, release | Not started |

## What exists after P1

Everything below runs in test mode over synthetic data only. Nothing here authenticates a real
person or touches real data.

| Component | State | Evidence |
|---|---|---|
| Fail-closed settings (`pel_core.settings`); unknown `PEL_*` variables refuse to start | Implemented, unit-tested | `tests/unit/test_settings.py` |
| Typed contracts (`pel_core.schemas`) | Implemented, contract-tested | `tests/contract/test_schemas.py` |
| Synthetic finance dataset (`pel_core.synthetic`) | Implemented, digest pinned | `tests/unit/test_synthetic.py` |
| Read-only preflight (`pel_core.preflight`) | Implemented, run on this Spark | `tests/unit/test_preflight.py` |
| Test identity provider (`pel_core.identity.dev`) | Implemented, **test mode only**; not an authentication system | `tests/unit/test_identity_dev.py` |
| Policy engine interface and in-code allow-table (`pel_core.policy`) | Implemented, **test mode rules only** | `tests/unit/test_policy_engine.py` |
| Capability registry (`pel_core.registry`): `list_capabilities`, `compute_privately` | Implemented; published schemas proven equal to the enforced ones | `tests/unit/test_guards_and_registry.py` |
| Synthetic aggregate store (`pel_core.runtime.aggregate`), one constant SQL statement | Implemented, **mock** | `tests/unit/test_guards_and_registry.py` |
| Input guard and release guard (`pel_core.guard`) | Implemented, unit-tested | `tests/unit/test_guards_and_registry.py` |
| Metadata-only audit log (`pel_core.audit`) | Implemented; in memory and log lines, **not durable, not signed** | `tests/unit/test_gateway_service.py` |
| Gateway control loop (`pel_core.gateway.service`), order fixed by ADR-0009 | Implemented | `tests/unit/test_gateway_service.py` |
| MCP server over Streamable HTTP on `127.0.0.1` (`pel_core.gateway`) | Implemented; tested through the SDK client on protocol `2026-07-28` and `2025-11-25`, and as a separate process | `tests/integration/` |
| Repository hygiene, secret scan, test-only code-path checks | Implemented, tested | `tests/security/` |
| Connection from a Mac | **Not run** | `docs/P1_MAC_TEST.md` |
| Real identity, real policy engine, TLS, durable storage, receipts, disclosure ledger | **Not implemented** | P2 |

## Adapter status

Labels: `proposed` · `mock-tested` · `device-verified` · `unsupported` · `deferred`.
One adapter exists: the synthetic aggregate, which is a mock. Nothing has touched a model, a GPU or
a real data source, so nothing is `device-verified`.

| Adapter | Capability | Planned phase | Status |
|---|---|---|---|
| Private aggregate (synthetic SQL template, in-memory SQLite) | `compute_privately` | P1 | **mock-tested** |
| Mock application | lifecycle contract | P3 | proposed |
| Ollama | `generate_text`, `generate_embeddings` | P4 | proposed |
| vLLM (single device) | `generate_text` | P4 | proposed |
| System telemetry (read-only) | `get_system_status` | P4 | proposed |
| TensorRT-LLM | `generate_text` | after P4 | deferred |
| ComfyUI (approved templates) | `generate_image` | P5 | proposed |
| Local VLM | `analyze_image` | P5 | proposed |
| Qdrant + local embeddings | `search_documents`, `analyze_document` | P5 | proposed |
| ComfyUI video | `generate_video` | P5 or later | deferred (decision D7) |
| Unsloth | `submit_training_job` | P7 | proposed |
| Model Optimizer | `quantize_model` | P7 | proposed |
| txt2kg | `build_knowledge_graph` | P7 | proposed |
| OpenShell agent worker | `submit_code_task` | P7 | proposed |
| Every other entry in blueprint sections 19–20 | — | unscheduled | proposed (inventory only) |

## P1 verification

Machine: NVIDIA DGX Spark, aarch64, DGX OS 7.2.3 / Ubuntu 24.04.4, Python 3.13.11, uv 0.10.12.
Date: 2026-12-20. Added pins: `starlette==1.11.2`, `uvicorn==0.58.0`; dev: `anyio==4.16.0`,
`httpx2==2.18.1`, `jsonschema==4.26.0` (all were already installed as dependencies of `mcp`).

| Command | Result |
|---|---|
| `make lint` | `All checks passed!` |
| `make typecheck` | `Success: no issues found in 52 source files` (mypy strict) |
| `make test` | `390 passed` |
| `make test-acceptance` | `191 passed` (service level 111, real HTTP 65, separate process 15) |
| `make test-security` | `17 passed`, then secret scan clean |
| `make check` | exit 0 |
| `uv run --isolated --python 3.12 pytest` | `390 passed` |
| Mutation check (throwaway script, not in the repository) | 23 deliberate breakages of security controls; 19 caught at first, 4 exposed missing tests, tests added, then 23 of 23 caught |
| Manual run: `make run-dev` equivalent on port 18765, separate client process | Listener `127.0.0.1` only; token file mode `600`; results below; exit code 0; token file removed |

Acceptance tests:

| # | Case | Result | Where |
|---|---|---|---|
| A1 | Analyst, average salary, engineering | `128907`, format `aggregate`, policy `financial_reporting_v1`, nothing else | service, HTTP ×2 protocols, process |
| A2 | No, wrong or expired credential | HTTP 401 with a `Bearer` challenge; no tool name in the body; nothing audited | HTTP |
| A3 | Tool listing per caller | Analyst sees 2 tools, employee and external agent see 1, unenrolled device sees 0 | service, HTTP ×2 |
| A4 | Hidden tool called by name | `POLICY_DENIED`, byte-identical on the wire to a non-existent tool | service, HTTP ×2, raw HTTP |
| A5 | Raw rows, unregistered operations, `run_sql`-style tools | `INVALID_SCHEMA` or `POLICY_DENIED`; store never queried | service, HTTP ×2, process |
| A6 | Department with 6 people | `RELEASE_DENIED` for average, total and count | service, HTTP ×2, process |
| A7 | Caller adds `role`, `user`, `tenant_id`, `purpose`, `destination` | `INVALID_SCHEMA`; tenant always from the credential | service, HTTP ×2 |
| A8 | Injection strings in every argument | `INVALID_SCHEMA`; store never queried | service, HTTP ×2 |
| A9 | Scan of every response, header, error, log line and audit event | No canary marker and no individual salary | service, HTTP |
| A10 | Real mode, or test mode without both test switches, or an unknown `PEL_*` variable | Exit code 2, nothing listening, no token file | process |
| A11 | Allow and deny against a separate server process | Same results as in-process; loopback only | process |
| A12 | Mac MCP host over an SSH port-forward | **Not run** | `docs/P1_MAC_TEST.md` |

## P0 verification

Machine: NVIDIA DGX Spark, aarch64, DGX OS 7.2.3 / Ubuntu 24.04.4, Python 3.13.11, uv 0.10.12.
Date: 2026-12-20. Pinned: `mcp==2.4.0`, `pydantic==2.14.4`, `pydantic-settings==2.16.4`,
`pytest==9.2.0`, `ruff==0.17.8`, `mypy==2.5.0`, `detect-secrets==1.5.0`.

| Command | Result |
|---|---|
| `rm -rf .venv && make bootstrap` | Environment rebuilt from `uv.lock` |
| `make lint` | `All checks passed!` · `35 files already formatted` |
| `make typecheck` | `Success: no issues found in 19 source files` (mypy strict) |
| `make test` | `103 passed` |
| `make test-contracts` | `59 passed` |
| `make test-security` | `7 passed`, then secret scan clean |
| `make secrets-scan` with a planted fake AWS-style key | Failed with exit 2, as it should; file removed |
| `uv run --isolated --python 3.12 pytest` | `103 passed` (lower bound of `requires-python`) |
| `make spark-preflight` | Ran; reported aarch64, 121.7 GiB total memory, GPU memory `N/A`, 0 running containers, ports 22/3389/28734 on all interfaces |

Allowed and denied demonstration for this phase:

- Allowed: `PEL_MODE=test PEL_ENABLE_TEST_IDENTITY=true` → settings load (`started: test`).
- Denied: `PEL_ENABLE_TEST_IDENTITY=true` with mode unset (real) → process exits 1 with
  `refusing to start: test-only settings are enabled in real mode: PEL_ENABLE_TEST_IDENTITY`.

## Not verified

- **A12: nothing has been run from a Mac, and no third-party MCP host has connected.** Only the
  SDK's own client has talked to the gateway. A host that requires OAuth sign-in for remote
  servers will not connect to P1.
- **CI has never run.** `.github/workflows/ci.yml` exists but there is no remote. Whether the
  `ubuntu-24.04-arm` runner is available to this account is unknown.
- **Timing.** A hidden tool and a non-existent tool return identical bytes; whether they take
  measurably different time was not measured.
- **Load and long runs.** One concurrency test (12 threads, 120 requests) passes; nothing larger.
- **`cedarpy`.** Wheel availability was checked on PyPI; it is not installed or exercised.

## Known limits of P1 (by design, fixed in the phase named)

- The identity is a test stand-in: opaque tokens in a file, no audience, no device binding, no
  revocation list (P2).
- HTTP without TLS, on loopback only (P2, decision D2).
- No cumulative disclosure ledger. Exact totals, counts and averages over fixed, disjoint groups
  are released as often as asked. A group floor alone does not stop reconstruction once
  overlapping filters exist, so no filter is added before the ledger (P2).
- `RELEASE_DENIED` tells an authorized analyst that a group is smaller than ten.
- Audit events are not durable, chained or signed; `receipt_id` is always `null` (P2).
- No rate limiting.

## Deviations from the plan as first written

- Package lives at `src/pel_core/`, not a top-level `core/` (ADR-0001).
- The preflight is a module (`python -m pel_core.preflight`), not a file under `scripts/`.
- `fastapi` is not a dependency yet. Nothing imports it in P0; it is added in the phase that
  serves the management API.
- Added error code `INTERNAL_ERROR` beyond the blueprint's eleven (ADR-0008).
- Added a second synthetic tenant so cross-tenant tests have data from P1 on.
- P1: the policy rules live in `src/pel_core/policy/demo.py`, not in a top-level `policies/`
  directory. Loading policy from files belongs to decision D3.
- P1: no `UNAUTHORIZED` tool result is normally seen by a client. A missing or bad credential is
  refused with HTTP 401 before MCP processing (ADR-0009).
- P1: `Settings` now rejects any unknown `PEL_*` environment variable. P0 ignored them.
- P1: `starlette` and `uvicorn` became direct pinned dependencies because the gateway imports them.
