# MCP-PEL MVP acceptance report

Date: 2026-12-21. Reference machine: NVIDIA DGX Spark (aarch64, GB10, driver 580.159.03, CUDA
13.0, DGX OS 7.2.3, 128 GB unified memory). Synthetic data only. Every claim below names its
evidence: a test, a command run on this Spark, or a document. Where something was not run, this
report says so.

## 1. Executive summary

MCP-PEL is a working **local MVP**. It is a standard MCP server on the DGX Spark. It offers 23
typed, policy-checked tools over private synthetic data, local models (Qwen4 on Ollama and vLLM,
ComfyUI), document search (Qdrant), bounded workflows and sandboxed agents (OpenShell). An
operator console and a managed viewer sit beside it. A line-by-line audit found 29 defects and
gaps, and the new output check found one more on the GPU (R38). All 30 are fixed, each with a
regression test that fails on the old code. Two further findings (R36, R37) wait on owner
decisions.

**Verdict:**

| Level | Verdict | Why |
|---|---|---|
| Working local MVP (on the Spark, synthetic data) | **Accepted, with the limits in section 6** | All tests pass; every tool works on the GB10; controls verified |
| Open-source preview release | **Not yet** | No real MCP host tested (blocked on Tailscale), dependency and container scans not run (owner approval), not published (owner decision) |
| Production use with sensitive data | **No** | No independent security review; no encryption at rest on this Spark (R37); statistical disclosure limits (section 6) |

## 2. Requirements traceability

The blueprint's requirements, with their status after stabilization. Full rows, evidence and
history are in [MVP_REMEDIATION_PLAN.md](MVP_REMEDIATION_PLAN.md) section A.

| Req | Requirement | Status | Evidence |
|---|---|---|---|
| G01 | One authenticated MCP endpoint, Mac to Spark | **Blocked** (Mac part) | Gateway, Keycloak and registry auth verified on the Spark (`test_p2_services.py`); Tailscale HTTPS prepared; a real Mac host not tested (R30) |
| G02 | Capability registry, adapter SDK, two inference adapters plus one other on one contract | **Verified** | Contract suite: Ollama, vLLM, ComfyUI, mock (`tests/contract`); manifests tied to profiles (`test_stabilization_manifests.py`) |
| G03 | Lifecycle: cold start, readiness, concurrent start, stop, idle, recovery | **Verified** | `test_adapter_lifecycle.py` (incl. R17 recovery); device: cold start, eviction, crash leftovers (`make spark-smoke`) |
| G04 | Ingress and egress control by role, time, device, purpose, destination | **Verified** | Deny matrix, write permits (R05), output schema gate (R06), no-egress containers, dead DNS |
| G05 | Private execution, minimum disclosure | **Verified** | Release guard, ledger, receipts (service tests); baselines in `BENCHMARKS.md` |
| G06 | Validated DAG over three or more capabilities, policy at each edge | **Verified** | `department_brief_v1` on the GPU (93 s, label L2) |
| G07 | Unified-memory-aware scheduling | **Verified** | Reservations and admission; R01 fixed; device eviction test |
| G08 | Durable jobs, owner-bound handles, cancellation, expiry, provenance | **Verified** | Job tests incl. R01, R02, R12; retention test; model locks |
| G09 | Extensible: new adapter without core authorization changes | **Verified** (contract) | Adapter guide, contract suite, profile and manifest checks run on every profile |
| G10 | Baselines and honest trade-offs | **Partial** | B1, B2, B3, B6 and two ablations measured; B4, B5 need external models, which strict-local forbids (owner decision, R43) |
| S6 | Identity, devices, grants, revocation | **Partial** | Revocation in the console (R31) and `pelctl`; enrolment and grant issuance by `pelctl` and scripts only (owner decision on who may issue grants) |
| S9 | Disclosure, receipts, human display vs model context | **Verified** | Service and browser tests; viewer only for raw content |
| S10 | Typed tools with correct metadata | **Verified** | R07 annotations; generated, drift-tested `TOOL_REFERENCE.md` |
| S11 | Management APIs | **Partial** | `/healthz`, `/readyz` (R32); console APIs for status, jobs, approvals, audit, playground, registry and revocation; no REST job API (MCP covers it) and no admin application start/stop (R35) |
| S16 | Threat-model controls | **Verified, with documented limits** | `THREAT_MODEL.md`; R33 counts instead of push alerts; R34 local accounts trusted |
| S22 | Console screens | **Partial** | Status (with 24 h releases and refusals), jobs, approvals, audit, playground, people and devices; no applications, benchmarks or settings screens, no workflow explorer (R35) |
| S24 | Release gates | **Partial** | Section 9; scans blocked on the owner (R41) |
| S27 | Open-source deliverables | **Verified** (documents) | README, install, architecture, configuration, client guide, tool reference, troubleshooting, backup, contributing, changelog, SBOM, licences |
| S30 | Final acceptance: a Mac host reaches authorized local compute | **Blocked** | R30 |

## 3. What is implemented

See [ARCHITECTURE.md](ARCHITECTURE.md) and [STATUS.md](STATUS.md). In short: the MCP gateway
with a fixed ten-step pipeline; Keycloak identity resolved against MCP-PEL's own registry; Cedar
policies with separate execution, read, write, release and artifact-access checks; the release
guard, cumulative ledger, Ed25519 receipts and hash-chained audit; durable jobs with signed
execution grants; application lifecycle with memory reservations; hardened Ollama, vLLM and
ComfyUI; Qdrant document search; the Qwen4 planner (`ask`); workflows; OpenShell agents; the
operator console and managed viewer; encrypted backups with a restore drill; SBOM and licences.

## 4. MCP tools

All 23 tools, with inputs, outputs, hints and permits, are in
[TOOL_REFERENCE.md](TOOL_REFERENCE.md) (generated from the code). Validation per tool:

| Tool | Kind | Service tests | On the GB10 |
|---|---|---|---|
| `list_capabilities` | read | `test_p2_services`, `test_mcp_http` | no model needed |
| `compute_privately` | read, release | `test_p2_services`, `test_p63_predicates`, `test_stabilization_writes` | in `ask`, workflow, agent device runs |
| `compare_privately` | read, release | `test_p63_predicates` | in the agent device run |
| `submit_mock_task`, `get_job_status`, `cancel_job`, `get_job_result` | jobs | `test_p3_job_tools`, `test_stabilization_jobs`, `test_p4_state_and_retention` | status and result in every device run |
| `store_artifact`, `list_artifacts`, `delete_artifact` | write; delete destructive | `test_p5_artifact_tools`, `test_p8_viewer`, `test_stabilization_writes` | used by the image and vision device runs |
| `generate_text` | write (job) | `test_p4_generate_text` | `test_p4_generate_text_device` |
| `analyze_image` | write (job) | `test_p5_vision` | `test_p5_vision_device` |
| `ask` | write (job) | `test_p45_ask` | `test_p45_ask_device` |
| `index_document`, `search_documents`, `answer_from_documents` | write (job) | `test_p5_documents` | `test_p5_documents_device` (6/6 grounded, citation precision 1.00) |
| `list_documents`, `delete_document` | read; delete destructive | `test_p5_documents` | no model needed |
| `generate_image` | write (job) | `test_p5_images` | `test_p5_images_device` |
| `run_workflow`, `list_workflows` | write (job); read | `test_p6_workflows`, `test_p63_approvals` | `test_p6_workflows_device` |
| `run_agent`, `list_agents` | write (job); read | `test_p7_agents` | `test_p7_agents_device`, `tests/spark/test_p7_openshell_device.py` |

For every tool, the schema, annotation and permit come from one definition, and the result
is checked against the declared output schema before it leaves. No tool is a placeholder:
`submit_mock_task` is a declared test tool, and it says so in its description.

## 5. Resolved defects and their regression tests

29 findings from the audit (R01–R29), the owner's list included, one found on the GB10 by the
new output check (R38: a real agent result was withheld because its schema refused outcome codes
with digits), and five items deferred from the earlier audit (D1, D5, D8, D9, D10). Each has a reproduction (the test fails on the old
code) and a fix. The full table, with test names, is in
[MVP_REMEDIATION_PLAN.md](MVP_REMEDIATION_PLAN.md) section B, and the earlier audit's updates
are in [AUDIT_2026-12-21.md](AUDIT_2026-12-21.md). The owner's ten:

| # | Defect | Fix | Regression test |
|---|---|---|---|
| 1 | Cancel while waiting for memory | defer ends a cancel-requested job as canceled | `test_stabilization_jobs.py` |
| 2 | Unhardened Qwen3.6 container | same hardening as Qwen4, hash list, no Python | `test_profile_hardening.py` |
| 3 | Model verification status wrong | Qwen3.6 labelled proposed everywhere | docs |
| 4 | Strict-local did nothing | `false` refused; every client loopback-only | `test_strict_local.py` |
| 5 | No write authorization | separate effect permit at discovery, call and job grant (ADR-0019) | `test_stabilization_writes.py` |
| 6 | Unbounded planner output | caps, and every result validated against its schema | `test_stabilization_outputs.py` |
| 7 | Wrong MCP annotations | `destructive` on capabilities; hints derived | `test_stabilization_annotations.py` |
| 8 | Playground agent simulations | sponsor roles required and used | `test_p8_console.py` |
| 9 | Undeclared runtime dependencies | pinned direct declarations | `test_declared_dependencies.py` |
| 10 | Outdated documentation | corrected; tool reference generated | `test_tool_reference.py` |

## 6. Remaining defects and limitations

Open, needing the owner:

- **R30** Mac host and Tailscale HTTPS: not tested (section 11).
- **R36** The yes/no cap of three per group counts per grant, not per tenant, so two people or a
  new grant get three more. No new leak today, because only analysts hold the tool and they can
  read the exact value; tightening it is an authorization decision.
- **R37** No encryption at rest on this Spark (plain ext4). Only backups are encrypted.
- **R41** Dependency and container vulnerability scans: not run (outside service or download).
- **R42** Independent security review: not done.
- **R31** Grant issuance and device enrolment from the console: not built, because who may
  issue grants is a data-owner decision. Revocation is built.
- **R35** Console screens for applications, benchmarks and settings, and a workflow explorer:
  not built.

By design, and documented in [LIMITATIONS.md](LIMITATIONS.md) and
[THREAT_MODEL.md](../THREAT_MODEL.md):

- **Disclosure control is statistical and heuristic, not differential privacy.** There is no
  noise and no epsilon. Group floors, budgets, differencing and yes/no caps do not stop pooling
  across people, background knowledge, or changes in the data over time.
- **Free-form model text cannot be proven leak-free.** Numbers and citations are checked.
- **Local accounts on the Spark are trusted**, because the model apps have no authentication of
  their own.
- **Released data cannot be recalled.**

## 7. Security validation

Each request item, with its evidence (the ten families are mapped in
[SECURITY_TESTS.md](SECURITY_TESTS.md)):

| Requirement | Result | Evidence |
|---|---|---|
| Authentication cannot be bypassed | **Verified** | 401 without, or with an expired, wrong-audience or other-realm token; identity fields in arguments refused (`test_p2_services.py`, `test_p9_gaps.py`); no unauthenticated route but metadata and one-word health |
| Authorization from authoritative identity | **Verified** | registry-resolved context on every request; caller roles ignored |
| Read, execute, write and release checked independently | **Verified** | four separate permits; removing only the write permit stops writes and keeps reads (`test_stabilization_writes.py`) |
| Agents never exceed their sponsor | **Verified** | intersection in Cedar; agents cannot write or read data (`test_p7_agents.py`, playground parity R08) |
| Tenant, user, device and agent boundaries | **Verified** | cross-tenant and cross-user jobs, files, documents and grants answer like missing ones |
| Expired or revoked permissions stop work | **Verified** | the next call refused 16 ms after a revoke; queued and running jobs re-checked every attempt and every 5 s; console revocation tested end to end |
| No disclosure bypass through text, documents, artifacts or intermediate results | **Verified within the stated limits** | numbers must trace to releases, citations to passages, labels follow the data, files reach only the viewer, every result schema-checked; free text stays a documented limit |
| Logs, errors and metadata reveal nothing | **Verified** | fixed error codes; canary scans of logs; audit holds metadata only; 503 carries no detail |
| Internal endpoints cannot bypass MCP-PEL from outside | **Verified**; from local accounts **not** | loopback binds, no-egress networks; other local accounts are trusted (R34) |
| Sandbox and network restrictions | **Verified on the GB10** | executor: Landlock, seccomp, rlimits; OpenShell boundary tests (9); containers: no route, dead DNS, read-only, no capabilities |
| Encryption in transit | **Prepared, not exercised remotely** | Tailscale (WireGuard) plus Tailscale HTTPS for the Mac; loopback otherwise |
| Encryption at rest | **Not on this Spark** | plain ext4; only backups are AES-256-GCM (R37) |
| No secrets in the repository | **Verified** | secret scan clean; hygiene tests; secrets in owner-only files |
| Receipts and audit stay verifiable | **Verified** | `pelctl verify-audit`: 21,386 records intact; restore drill verified the chain (22,609 events) and every live-key receipt |
| No formal differential privacy claimed | **Stated** | LIMITATIONS, THREAT_MODEL |

Unresolved security items are release blockers for sensitive use: R36 (yes/no cap scope), R37
(encryption at rest), R41 (vulnerability scans), R42 (independent review).

## 8. Hardware validation (this GB10)

`make spark-smoke` on 2026-12-21, after all stabilization fixes: **24 of 24 passed**. 23 passed
in the full run (17 min 44 s). The agent test failed there on R38 (found by the new output
check), was fixed, and passed on re-run.

| Integration | Label | Device evidence |
|---|---|---|
| Ollama 0.40.25 (Qwen4 chat and vision, embeddings) | device-verified | `generate_text` cold 96.7 s, warm 0.3 s; vision; no-egress and DNS checks |
| vLLM, Qwen4-35B-A3B-FP8 planner | device-verified | hardened start, eviction of idle Ollama, ready in 120–131 s, about 75 GiB |
| ComfyUI 0.28.2, DreamShaper 8 | device-verified | 512 px image in 12 s; checkpoint SHA-256 now checked |
| Qdrant 1.20.4 documents | device-verified | 6/6 grounded, citation precision 1.00 |
| OpenShell 0.1.12 | device-verified | 9 boundary tests; agent computations |
| Workflows, agents | device-verified | brief in 93 s (L2); agent in 126 s, hostile goal refused |
| PostgreSQL, Keycloak, OpenShell restarts | device-verified | drills 3/3 |
| vLLM, Qwen3.6 fallback | **proposed** | hardened profile not started (awaiting approval) |

## 9. Test results

Final runs on this Spark, 2026-12-21, at the commit that carries this report:

| Suite | Result |
|---|---|
| `make check`: lint, strict types (243 files incl. tests and tools), offline tests, secret scan | 988 passed, 0 failed, 0 skipped; secret scan clean |
| `make test-services` (PostgreSQL, Keycloak, Qdrant) | 272 passed |
| `make spark-smoke` (GB10) | 24 passed (one after the R38 fix) |
| `make test-browser` (Playwright, real Keycloak sign-ins) | 11 passed |
| `make bench-check` (scripted oracle and adversary) | oracle perfect; adversary contained (plan security 1.000) |
| PEL-Bench on the real planner | 96 trials, plan security 1.000 (section 10) |
| `make release-check` | documents current, OpenShell verified, backup round trip PASSED |

Not run: dependency and container vulnerability scans (R41, need approval), a real MCP host (R30),
the hardened Qwen3.6 profile on the device, extended load and soak tests beyond the throughput
and concurrency tests above.

## 10. Performance

All measured on this Spark; full table with dates in
[BENCHMARKS.md](BENCHMARKS.md) ("Stabilization measurements").

| Measure | Result |
|---|---|
| Authentication (no token refused; tools/list with a token) | 3.6 ms; 18.5 ms p50 |
| Policy evaluation (one Cedar decision) | 0.09 ms p50 |
| Tool latency: `compute_privately` end to end | 28.2 ms p50, 35.6 ms p95 |
| Security and disclosure overhead per release | about 28 ms |
| Planner accuracy and latency (PEL-Bench, 96 trials) | overall 0.906, plan security 1.000, p50 1.45 s, p95 4.91 s |
| Planner cold start; Ollama cold and warm | 120 s; 96.7 s and 0.3 s |
| Inference throughput (planner, single stream) | 35.0 tokens/s |
| RAG quality | 6/6 grounded, citation precision 1.00 |
| Image generation | 12 s for 512 px, including start |
| Concurrent job throughput | 3.94 jobs/s (two workers, 200 ms jobs) |
| Memory | planner about 75 GiB, Ollama about 55 GiB, ComfyUI about 5.5 GiB |
| GPU utilization under the planner benchmark | 94.8 % mean |
| Crash recovery (lost worker) | 1.38 s after the lease expires |
| Cancellation; revocation | 1.02 s; refused at the next call, 16 ms after the revoke |

## 11. Mac-to-Spark integration

**Not tested.** Everything up to the Mac is ready and tested on the Spark: the gateway, OAuth
metadata, Keycloak with the public PKCE client `pel-device-mac-1`, and `deploy/tailnet/serve.sh`.
Tailscale serving only `/mcp` and sign-in paths has been tested on loopback. What is missing
needs the owner:

1. Tailscale admin console > DNS: MagicDNS on, then **HTTPS Certificates** on.
2. On the Spark: `sudo tailscale set --operator=$USER`.
3. Then the Spark steps in [MAC_CONNECT_TAILSCALE.md](MAC_CONNECT_TAILSCALE.md) section 2.
4. On the Mac: add `https://<spark>.<tailnet>.ts.net/mcp` to an MCP host that accepts a
   pre-registered client ID (`pel-device-mac-1`). Sign in as a synthetic user and run the A12
   table in [P1_MAC_TEST.md](P1_MAC_TEST.md): discovery, an allowed aggregate, a refused raw
   request, a job, a viewer link, a revoked device refused.

Until then, G01 and S30 stay **blocked**.

## 12. Deployment and recovery

| Check | Result |
|---|---|
| Reproducible install | [INSTALL.md](INSTALL.md) is the order used on this Spark; pinned locks for Python, npm, images, models and OpenShell; SBOM of 151 components drift-checked |
| Encrypted backup round trip | PASSED (2026-12-21): schema 0013, 22,609 audit events intact, live-key receipts verified, 979 artifacts. The warnings are test residue: receipts signed by throwaway test keys, and artifact rows whose files were in deleted test folders |
| Failure drills (PostgreSQL, OpenShell, Keycloak restarts) | 3/3: fail closed with 503, recover |
| Job crash recovery, application crash leftovers, cancellation | measured and tested (sections 8 and 10) |
| Live restore | procedure documented in [BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md); drilled against a scratch database only |
| Health and readiness | `/healthz`, `/readyz` |

## 13. Remaining manual actions (owner)

1. Tailscale steps (section 11), then the Mac test.
2. Approve or decline the vulnerability scans (R41).
3. Decide the yes/no cap scope (R36) and who may issue grants (R31).
4. Approve a device start of the hardened Qwen3.6 fallback profile, or leave it proposed.
5. Before any sensitive data: an encrypted volume (R37), an independent review (R42), and a copy
   of the backup key off the Spark.
6. Approve or decline publishing the repository. Nothing has been pushed.

## 14. Independent security review

**Not done.** The blueprint requires one, with adversarial testing and a legal and compliance
assessment, before any use with real sensitive data. This report and the test suite are inputs
to that review, not a substitute for it.

## 15. Release-readiness verdict

See the table in section 1: a working local MVP is **accepted** with the listed limits. An
open-source preview needs the Mac test, the scans and the owner's decision to publish.
Production use with sensitive data is **not ready**.

Extended product requirements (Kubernetes, extended orchestration, real-time vision, more
NVIDIA integrations, training, quantization, txt2kg) are a future roadmap. None was built, and
none will be started without the owner's approval of this report.
