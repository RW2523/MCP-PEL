# Status

Last updated 2026-12-20, end of P0. This file records what exists and what has actually been run.
"Verified" always names the machine and the command.

## Phases

| Phase | Scope | State |
|---|---|---|
| P0 | Repository, decisions, schemas, fixtures, CI | **Complete** on the DGX Spark; see verification below |
| P1 | Mac MCP client → Spark gateway → synthetic aggregate, allow and deny | Not started |
| P2 | Real identity, policy, release contracts, ledger, receipts | Not started — needs decisions D2, D3, D4 |
| P3 | Registry, mock lifecycle, durable jobs, artifacts, cancellation | Not started |
| P4 | Ollama and vLLM adapters, hardware smoke tests | Not started — needs decision D6 |
| P5 | ComfyUI template, local VLM, RAG | Not started — needs decision D7 |
| P6 | Bounded DAG, PCAD, scheduling, benchmarks | Not started |
| P7 | Training, quantization, agent workers | Not started |
| P8 | Operator console, approvals, managed viewer | Not started |
| P9 | Hardening, Spark verification, release | Not started |

## What exists after P0

| Component | State | Evidence |
|---|---|---|
| Fail-closed settings (`pel_core.settings`) | Implemented, unit-tested | `tests/unit/test_settings.py` |
| Typed contracts (`pel_core.schemas`): `TrustedContext`, `PolicyDecision`, `OutputContract`, `ReleaseEnvelope`, `SafeError`, `CapabilityDefinition` | Implemented, contract-tested | `tests/contract/test_schemas.py` |
| Synthetic finance dataset (`pel_core.synthetic`) | Implemented, unit-tested, digest pinned | `tests/unit/test_synthetic.py` |
| Read-only preflight (`pel_core.preflight`) | Implemented, unit-tested, run on this Spark | `tests/unit/test_preflight.py`, `make spark-preflight` |
| Repository hygiene and secret scan | Implemented, tested, negative-tested with a planted fake key | `tests/security/test_repo_hygiene.py`, `make secrets-scan` |
| MCP gateway, identity resolver, policy evaluator, release guard, audit log | **Not implemented** | P1 |
| Any connection from a Mac | **Not implemented** | P1 |

## Adapter status

Labels: `proposed` · `mock-tested` · `device-verified` · `unsupported` · `deferred`.
No adapter exists yet, so nothing is above `proposed`.

| Adapter | Capability | Planned phase | Status |
|---|---|---|---|
| Private aggregate (synthetic SQL template) | `compute_privately` | P1 | proposed |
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

- **CI has never run.** `.github/workflows/ci.yml` exists but there is no remote. Whether the
  `ubuntu-24.04-arm` runner is available to this account is unknown.
- **Nothing has been built or run on a Mac.** Ticket PEL-001 asks for install on Mac and Spark;
  only the Spark half is done.
- **The MCP SDK's behaviour.** Only its version, module list and protocol constants were read
  (ADR-0002). No server code uses it yet.
- **`cedarpy`.** Wheel availability was checked on PyPI; it is not installed or exercised.
- The contracts are a first cut. P1 is their first real consumer and may reshape them.

## Deviations from the plan as first written

- Package lives at `src/pel_core/`, not a top-level `core/` (ADR-0001).
- The preflight is a module (`python -m pel_core.preflight`), not a file under `scripts/`.
- `fastapi` is not a dependency yet. Nothing imports it in P0; it is added in the phase that
  serves the management API.
- Added error code `INTERNAL_ERROR` beyond the blueprint's eleven (ADR-0008).
- Added a second synthetic tenant so cross-tenant tests have data from P1 on.
