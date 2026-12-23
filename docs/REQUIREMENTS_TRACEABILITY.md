# Requirements traceability matrix (final acceptance)

Prepared 2026-12-22 for the owner's final acceptance report. Repository state: local branch
`final-stabilization`, commit `18f7ca6` plus uncommitted edits (ADR-0028 K3s mode, ADR-0029
confined adapter steps and budgets, ADR-0030 monitoring, planner extension, final security
fixes). Read-only work: no tests, builds or services were run to write this file. Evidence is
cited from code, tests, ADRs, recorded device runs and status documents. Where code or tests
disagree with a status document, the row follows the code and says so (section 10 lists the
contradictions).

## 0. How to read this

**Status** (exactly one per row):

| Status | Meaning |
|---|---|
| `verified on device` | A `spark`-marked or device test, or a recorded run on this GB10, proves it (cited) |
| `implemented, tested off-device` | Unit, service (real local PostgreSQL/Keycloak/Qdrant) or browser tests only |
| `implemented, untested` | Code or document exists; no automated test or recorded run proves it (for documents: no drift check) |
| `partial` | Some of the requirement exists; the note says what is missing |
| `mandatory missing` | Needed by the approved scope and not built |
| `deferred by owner` | Training, quantization, txt2kg, TensorRT-LLM, video, NOCA (CLAUDE.md, STATUS adapter table) |
| `upstream-limited` | Blocked by an upstream release or the hardware (OpenShell 0.1.13, GB10 GPU partitioning, DRA driver) |
| `optional / not adopted` | Optional in the source, or deliberately not adopted (reason in the note) |
| `awaiting owner approval` | Built or ready, and waits on an owner action or decision |

**Global caveats.**

1. **Most device evidence predates the confined-step path.** The `verified on device` rows for
   model, document and image capabilities rest mainly on GB10 runs made before ADR-0029 moved each
   adapter `execute` into its own confined process (`pel_core.sandbox.adapter_executor`). Since
   then the GB10 has recorded confined Ollama text and live-vision steps, kernel step budgets and
   the Ollama suites on K3s (`docs/BENCHMARKS.md` "Final stabilization"), but not the vLLM
   planner, ComfyUI or embedding steps confined, and no full `make spark-smoke` on the current
   tree. ADR-0029 line 3 still points to an "As built and verified" section that does not exist.
   See FIN-1 and section 8, item 1.
2. **36 MCP tools** are defined (`docs/TOOL_REFERENCE.md`, `grep -c '^### '`); 35 in production,
   since `submit_mock_task` is on only with `PEL_ENABLE_MOCK_JOBS`. The "38" given earlier in
   conversation was wrong. `tests/unit/test_stabilization_annotations.py` now checks the hints of
   all 36 (it checked a hand-made list of 32).
3. **CI.** GitHub Actions `ci.yml`: the arm64 job passes, the x86 `ubuntu-24.04` job fails
   `make test` on every push since 2026-12-22 16:02 UTC (E5a commit `5b7a146`; `gh run list`).
   `docs/STATUS.md` ("Not verified") says the cause (aarch64-only sandbox tests not skipped) is
   fixed on `final-stabilization`; that branch is not pushed, so no green x86 run exists yet.
4. The NVIDIA playbook catalog (blueprint sections 19–20) is inventory, not backlog: one summary
   row per category (section 1.16).
5. Status documents were being edited while this matrix was written; section 10 lists only
   contradictions still present when it was finished.

Tiers used in the evidence column: **O** offline (`make check`), **S** services
(`make test-services`), **B** browser (`make test-browser`), **D** device (`make spark-smoke`,
`make k3s-verify`, or a recorded GB10 run).

---

## 1. Blueprint (`docs/IMPLEMENTATION_BLUEPRINT.md`)

### 1.1 Section 2: goals G01–G10 and non-goals

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-2.G01 | One MCP endpoint, authenticated Mac-to-Spark access; bad, expired, wrong-audience credentials refused | verified on device | A12: Claude Code on the owner's Mac over Tailscale HTTPS (`docs/MVP_ACCEPTANCE_REPORT.md` §11); `tests/integration/test_mcp_http.py` (O); `tests/services/test_p2_services.py::test_identity_matrix` (S) | |
| BP-2.G02 | Registry and adapter SDK: two inference adapters plus one non-inference adapter pass the same contract tests | implemented, tested off-device | `tests/contract/test_adapter_contract_real.py`: the shared contract (manifest, idempotent start/stop, health, refusals without a grant, unknown operations, when stopped) on the real Ollama, vLLM and ComfyUI adapter classes against stand-in servers; each also runs on the device | Found and fixed: Ollama raised a raw transport error when its server was down (now `backend_unhealthy`) |
| BP-2.G03 | Lifecycle: cold start, readiness, idempotent concurrent start, stop, idle unload, recovery | verified on device | `tests/unit/test_adapter_lifecycle.py` (50 concurrent callers, one start; R17); device: vLLM evicts Ollama (P4.4), crash leftovers stopped (P4.3), `tests/spark/test_e1_unload_device.py` | The control plane is unchanged by ADR-0029 |
| BP-2.G04 | Role, time, device, purpose and destination control at ingress and egress; separate admin; no direct backend access | verified on device | identity matrix (S); `tests/services/test_stabilization_writes.py` (S); `tests/spark/test_ollama_device.py::test_the_container_cannot_reach_the_internet` (D); A12 refusals (D) | Other local accounts can reach loopback model ports (R34) |
| BP-2.G05 | Private execution; only an allowed aggregate, boolean, field or handle returned | verified on device | `tests/unit/test_receipts_ledger.py` (O); `tests/services/test_p63_predicates.py` (S); baselines measured on this Spark (`docs/BENCHMARKS.md` §1); A12 aggregate with receipt | Statistical, not differential privacy (`docs/LIMITATIONS.md`) |
| BP-2.G06 | Validated DAG over at least three capabilities; policy rechecked at each edge | verified on device | `department_brief_v1` on the GB10 (STATUS P6.1); `tests/services/test_p6_workflows_device.py`; `tests/services/test_p6_workflows.py` (S) | |
| BP-2.G07 | Unified-memory-aware scheduling; oversize jobs queued or refused; recovery | verified on device | `tests/services/test_p3_resources.py`, `test_p6_scheduler.py` (S); eviction on device (P4.4) | No test forces a real GPU OOM |
| BP-2.G08 | Durable jobs, owner-bound handles, cancellation, artifact expiry, model provenance | verified on device | `tests/services/test_p3_jobs.py`, `test_p3_job_tools.py`, `test_p3_artifacts.py` (S); model digests in `deploy/model-profiles/ollama-models.lock.json`; `generate_text` through jobs on the GB10 (P4.2) | |
| BP-2.G09 | New adapter without core authorization changes; manifest, schema, contract tests, docs | implemented, tested off-device | `docs/schemas/adapter-manifest.schema.json` (drift-tested), `tests/unit/test_stabilization_manifests.py`, `docs/references/APPLICATION_INTEGRATION_GUIDE.md` | K3s profiles (E6) were added without policy changes |
| BP-2.G10 | Baselines and honest trade-offs | partial | B1, B2, B3, B6 and two ablations, 30 repeats on this Spark (`docs/BENCHMARKS.md` §1) | B4, B5 not run (R43) |
| BP-2.NG1 | No arbitrary shell, Python, SQL or network commands | implemented, tested off-device | A5/A8 (`tests/unit/test_gateway_service.py`); `tests/security/test_test_only_code_paths.py::test_no_sql_is_built_from_strings_at_runtime`; confined executor has no execute right | |
| BP-2.NG2 | No autonomous installs or downloads; reviewed, pinned recipes only | implemented, untested | Owner approvals recorded in `CLAUDE.md`; owner-run `sudo deploy/k3s/install.sh`; digest pins in profiles | Process control |
| BP-2.NG3 | No custom crypto, no DP claim, LLM never the access authority | implemented, tested off-device | Ed25519 via `cryptography` (`src/pel_core/receipts/signing.py`); planner validator (`src/pel_core/planner/validate.py`); `docs/LIMITATIONS.md` | |

### 1.2 Section 3: architecture and trust boundaries

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-3.1a | Logical planes separate; admin and data authority apart | implemented, tested off-device | `tests/unit/test_console_policies.py` (12); `tests/services/test_p8_console.py::test_the_console_role_holds_no_data_authority`; ADR-0018 | |
| BP-3.1b | Model plans, retrieved data, tool output and hosts treated as untrusted | implemented, tested off-device | `THREAT_MODEL.md`; injection tests (SECURITY_TESTS family 4) | |
| BP-3.2a | Inbound path: authenticate, resolve grant, validate schema/size, policy, reserve, scoped worker capability | verified on device | ADR-0009 pipeline (`src/pel_core/gateway/service.py`); signed execution grants (P3.3); A12 | |
| BP-3.2b | Outbound path: classify, labels, destination and cumulative checks, atomic reserve, revalidate, sign, audit; fail closed; no streaming before verification | implemented, tested off-device | `src/pel_core/guard/release_guard.py`; R39 (checked before commit); `GatewayService._check_output`; tools return complete results only | |
| BP-3.3a | Strict mode: local-only inference, external network denied | verified on device | `tests/unit/test_strict_local.py` (R11); no-route containers and dead resolver on the GB10 (P7.3) | |
| BP-3.3b | Controlled hybrid mode | optional / not adopted | Only strict-local exists; E5b sends L0/L1 text to five allowlisted destinations only (ADR-0027) | |
| BP-3.3c | Standard authorized mode (direct permitted records) | optional / not adopted | — | See BP-18.3 for the HR managed view |

### 1.3 Section 4: modules

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-4.Client | PEL-Client: enrollment, token storage, bridge, receipt verification, managed display | partial | No own client: the Mac uses its own MCP host (A12); `pelctl verify-receipt`; managed viewer | By design no bridge (SECURITY_TESTS "Not applicable") |
| BP-4.Gateway | Discovery, call enforcement, schemas, quotas, safe errors, transport, cancellation | verified on device | `src/pel_core/gateway/`; A12; `tests/integration/test_mcp_http.py` | |
| BP-4.Identity | Human, tenant, device, agent, session; delegation; short-lived credentials; revocation | verified on device | `src/pel_core/identity/`; identity matrix (S); A12 grant expiry and revocation | |
| BP-4.Policy | Default-deny Cedar policy with purpose, time, device, destination, approval | implemented, tested off-device | `src/pel_core/policy/cedar.py`, `policies/*.toml`; `tests/unit/test_policy_engine.py` | |
| BP-4.Registry | Application, capability, model, resource, workflow registries | partial | Capabilities (`src/pel_core/registry/`), manifests (`adapters/manifests/`), workflows (`workflows/`), documents and artifacts tables | No model or general resource registry |
| BP-4.Planner | Interpretation, plan generation, DAG validation, bounded replan, PCAD | verified on device | `src/pel_core/planner/`; `ask` on the GB10 (P4.5); PEL-Bench device runs | |
| BP-4.Scheduler | Memory/CPU/disk/GPU reservations, queues, priority, fairness, admission | verified on device | `src/pel_core/resources.py`, `src/pel_core/jobs/pools.py`; pool throughput on the GB10 (E2) | GPU limits soft (BP-13.2g) |
| BP-4.Lifecycle | Provisioning integration, load/unload, leases, health, cleanup | verified on device | `src/pel_core/adapters/lifecycle.py`; P4.3/P4.4 device runs | Installs are owner-run scripts |
| BP-4.Runtime | Typed isolated workers; HTTP/CLI/library/container/agent adapters | partial | Adapters device-verified; confined steps device-recorded for Ollama only (FIN-1) |  |
| BP-4.Flow | Lineage, labels, propagation, cumulative accounting | verified on device | workflow result labelled L2 on the GB10 (P6.1); `tests/unit/test_agent_runner.py::test_compute_takes_the_label_of_everything_seen_not_only_its_references` | |
| BP-4.Context | Candidate representations, least-disclosing sufficient result | implemented, tested off-device | `src/pel_core/planner/pcad.py`; `tests/services/test_p63_predicates.py` | |
| BP-4.Guard | Independent input, action and output reference monitor | verified on device | `src/pel_core/guard/`; A12; device `ask` refusals (P4.5) | |
| BP-4.Audit | Decision ledger, signatures, metadata-only logs | verified on device | `tools/backup.py drill` PASSED (chain intact); `pelctl verify-audit` | |
| BP-4.Artifact | Private artifacts, opaque handles, separate display, expiry | verified on device | `src/pel_core/artifacts.py`; ComfyUI artifact owner-only on the GB10 (P5.4) | Not encrypted at rest (R37) |
| BP-4.Bench | Reproducible utility, privacy, latency, security evaluation | verified on device | `src/pel_core/bench/`; `docs/BENCHMARKS.md` §1–2 | |

### 1.4 Section 5: technology decisions

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-5.1 | Python, typed contracts, async HTTP | implemented, tested off-device | `pyproject.toml` (mypy strict); Starlette instead of FastAPI (STATUS "Deviations") | |
| BP-5.2 | Official MCP Python SDK, pinned | verified on device | `mcp==2.4.0`; `tests/security/test_repo_hygiene.py::test_installed_mcp_sdk_matches_the_pin`; A12 | |
| BP-5.3 | Streamable HTTP remote transport | verified on device | A12; protocols 2026-07-28 and 2025-11-25 (`tests/integration/test_mcp_http.py`) | No stdio bridge needed |
| BP-5.4 | Private network and TLS; mTLS where appropriate | partial | Tailscale HTTPS (P2.8) used by A12; OpenShell gateway mTLS (P7.1) | Device tokens not bound to a key (no DPoP or mTLS; STATUS "Known limits") |
| BP-5.5 | OAuth IdP (Keycloak), short-lived tokens, device enrollment | verified on device | Keycloak 26.8.3; PKCE client used by A12; 5-minute tokens | |
| BP-5.6 | Policy engine: OPA or Cedar, one for v1 | verified on device | Cedar (ADR-0005), every device run | |
| BP-5.7 | PostgreSQL for metadata, jobs and durable queue; protected artifact directory | verified on device | PostgreSQL 18.7, migrations 0001–0020; artifact dir mode 700 | |
| BP-5.8 | Knowledge: Qdrant; Neo4j/ArangoDB optional | verified on device | Qdrant 1.20.4 (P5.3) | Graph stores not adopted |
| BP-5.9a | Inference: Ollama, vLLM | verified on device | P4.1, P4.4 | |
| BP-5.9b | Inference: TensorRT-LLM | deferred by owner | STATUS adapter table | |
| BP-5.10 | Media: ComfyUI, local VLM; FFmpeg/Whisper later | verified on device | P5.2, P5.4, E4 | Video/audio deferred (BP-10.12c) |
| BP-5.11 | Training: Unsloth fixed LoRA job | deferred by owner | CLAUDE.md P7 decisions | |
| BP-5.12 | Isolation: restricted containers, OS controls, OpenShell | verified on device | `tests/spark/test_e3_boundary_device.py` 20/20; container lockdown checks | |
| BP-5.13 | UI: React, TypeScript, Vite | implemented, tested off-device | `console/`; `make test-browser` (13/13 after E1) | Tailwind not used |
| BP-5.14 | Observability: OpenTelemetry, local Prometheus, metadata-only logs | partial | Prometheus and Grafana running on this Spark (ADR-0030 "Verified") | No OpenTelemetry or tracing |
| BP-5.15 | Deployment: Docker Compose; Kubernetes later | verified on device | `deploy/compose.yaml`; K3s (ADR-0028, `make k3s-verify`) | |
| BP-5.16 | uv lock, pytest, ruff, mypy; mock CI; real Spark release gate | partial | `.github/workflows/ci.yml`; arm64 job green | x86 job red on `main` since 2026-12-22; fix unpushed (caveat 3) |

### 1.5 Section 6: identity, pairing, roles, time

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-6.1a | Server-resolved context (user, tenant, roles, agent, client, device, grant, purpose, recipient, expiry, policy version) | verified on device | `src/pel_core/identity/resolver.py`; identity matrix (S); A12 | |
| BP-6.1b | Caller-supplied role, tenant, destination or time never authoritative | implemented, tested off-device | A7 (`tests/unit/test_gateway_service.py::test_a7_identity_fields_in_arguments_are_rejected`); sweep of every tool schema `tests/unit/test_final_isolation.py::test_no_tool_takes_identity_from_its_arguments` | |
| BP-6.1c | Administrator enrolls device and client, binds scope, records approval | partial | `tools/keycloak_setup.py`, `pelctl seed-dev-registry`; console revokes only (R31) | No enrollment UI or API (owner decision) |
| BP-6.1d | Mac secure storage (Keychain) for tokens | optional / not adopted | Token storage is the MCP host's own | No PEL-Client |
| BP-6.1e | Delegated scope is an intersection, never an elevation | implemented, tested off-device | `tests/unit/test_policy_engine.py::test_delegation_intersects_with_the_sponsor`; `tests/services/test_p7_agents.py::test_an_agent_has_no_more_authority_than_its_owner` | |
| BP-6.2 | Distinct actions; finer scopes for mutating, costly, external and destructive actions | implemented, tested off-device | Write permit (ADR-0019, `tests/services/test_stabilization_writes.py`); effect-class gate `tests/unit/test_final_security.py::test_admin_and_unlisted_external_effects_are_refused_whatever_the_policy_says` | |
| BP-6.3a | UTC, short-lived tokens, fail closed on invalid time | implemented, tested off-device | injected clocks (`tests/unit/test_tokens.py`) | |
| BP-6.3b | Enforce at submission, start, each step, approval commit, release, artifact read, cancellation | implemented, tested off-device | 5 s re-check (`tests/unit/test_final_isolation.py::test_running_jobs_are_reauthorized_at_least_every_five_seconds`); `tests/services/test_final_steps.py` (fresh grants for long steps) | Grant revocation does not remove an owner's reads of their own artifacts (measured in `tests/services/test_final_isolation.py::test_a_grant_revoked_while_signed_in_to_the_viewer_matches_the_mcp_tools`); device revocation does |
| BP-6.3c | Purpose bound to an approved grant, never self-asserted | implemented, tested off-device | grants table `purpose`; A7 refusals | |
| BP-6.3d | Issuer, audience, expiry, signature, client validated; no token passthrough; no tokens in URLs or logs; replay and request limits | partial | `tests/unit/test_tokens.py`; confined steps hold no token (ADR-0029); canary log scans | No per-request rate limiting (STATUS "Known limits"); admission limits per person and tenant exist |

### 1.6 Section 7: resource classification and policy

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-7.1a | Register every protected resource type with owner, labels, permitted operations, storage reference | partial | Finance dataset, documents (migration 0007), artifacts, coding repositories, model locks, egress destinations | No general registry for databases, APIs, graphs, datasets or GPUs |
| BP-7.1b | L0–L4 labels; derived data inherits; no implicit downgrade | verified on device | L2 workflow result on the GB10; L3 documents cited without text (P5.3 device) | |
| BP-7.2a | Declarative policy compiled to the engine; deny overrides; missing rule denies | implemented, tested off-device | `src/pel_core/policy/cedar.py`; `tests/unit/test_policy_engine.py` | |
| BP-7.2b | Policy updates versioned and signed/approved; planners cannot modify policy | partial | Policy-set hash recorded at start (`_record_policy_version` in `src/pel_core/gateway/app.py`); files reviewed in Git | No policy signing or approval workflow |
| BP-7.2c | Narrow exceptions only where policy allows | implemented, tested off-device | approvals bound to plan digest (ADR-0016; `tests/services/test_p63_approvals.py`) | |
| BP-7.3a | Separate allow_execution, authorize_read, authorize_effect, allow_release, allow_artifact_access; decision with reason, version, expiry | implemented, tested off-device | four permits (`docs/MVP_ACCEPTANCE_REPORT.md` §7); `tests/unit/test_policy_engine.py::test_a_decision_never_outlives_the_grant` | |
| BP-7.3b | Atomic budget updates and receipts; no check/use races | implemented, tested off-device | `tests/services/test_p2_services.py::test_parallel_releases_against_a_budget_of_one` | |

### 1.7 Section 8: planner and PCAD

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-8.1a | Semantic capabilities; backend chosen by health, resources and policy | verified on device | `ask` on the GB10 (P4.5); E7 forecasts device test | |
| BP-8.1b | Deterministic rules first; model proposes, validator compiles to registered typed capabilities | verified on device | `src/pel_core/planner/validate.py`; PEL-Bench raw-unsafe rate 0.000 on every device run (`docs/BENCHMARKS.md` §2; `var/bench/v4-qwen4/` 2026-12-23) | |
| BP-8.1c | DAG validation: cycles, dangling nodes, types, limits, budget | implemented, tested off-device | `tests/unit/test_workflow_engine.py`, `test_workflow_templates.py` (22 validator rules) | |
| BP-8.1d | Predicate or aggregate before raw; registered query templates; no speculative effects | implemented, tested off-device | PCAD (ADR-0016); `compare_privately` | |
| BP-8.1e | Bounded replanning; no external LLM fallback; never blind write retries | implemented, tested off-device | `tests/services/test_p45_ask.py::test_replanning_is_bounded_even_when_the_model_keeps_trying`; `tests/unit/test_planner_and_bench.py::test_only_a_loopback_backend_is_accepted` | |
| BP-8.1f | Execution record holds model, adapter, contract and policy versions; no raw prompts or hidden reasoning stored | implemented, tested off-device | receipts (`src/pel_core/receipts/`); payload erased after 24 h (P4.3); prompts out of logs (`tests/services/test_p9_gaps.py::test_prompts_and_model_output_stay_out_of_logs`) | Job rows hold the request until retention |
| BP-8.2 | PCAD ranking by disclosure, latency, cost with measured inputs | implemented, tested off-device | `tests/unit/test_final_planner.py::test_pcad_latencies_are_measured_or_labelled`; ADR-0026 | |

### 1.8 Section 9: disclosure control

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-9.1a | Full authorized record only to an entitled managed human | implemented, tested off-device | Viewer (ADR-0018) and the HR managed view (ADR-0031): `tests/services/test_hr_managed_view.py`, browser | Synthetic records only |
| BP-9.1b | Field projection and deterministic redaction | optional / not adopted | Fixed typed outputs instead | Redaction deliberately not relied on |
| BP-9.1c | Opaque handles bound to subject and expiry, re-authorized on use | implemented, tested off-device | `tests/services/test_p3_artifacts.py`; hostile handles read as nothing | No pseudonyms for people |
| BP-9.1d | Aggregates with group floor, bounded templates, differencing protection | verified on device | A6; baselines on this Spark; A12 | |
| BP-9.1e | Summaries confidential until released; fixed templates; numbers traced | verified on device | `ask` grounded answers on the GB10; cited answers 6/6 grounded (P5.3) | Free text cannot be proven leak-free |
| BP-9.1f | Boolean predicates with composition control | implemented, tested off-device | cap of three per cohort per tenant (R36; `tests/services/test_p63_predicates.py::test_a_new_grant_does_not_reset_the_yes_no_cap`) | |
| BP-9.1g | Private artifact reference; owner-bound retrieval; no filesystem URL | verified on device | P5.4 device run (other user and tenant refused) | |
| BP-9.1h | Generic denials; no streaming of unverified tokens; nothing private in metadata, logs, progress | implemented, tested off-device | A4 byte-identical refusal; A9 canary scans | `RELEASE_DENIED` reveals a group under ten to an analyst (STATUS) |
| BP-9.2a | Lineage, separate labels, restrictive join until approved declassification | implemented, tested off-device | `src/pel_core/workflows/engine.py`; R14 | |
| BP-9.2b | Disclosure ledger across sessions; no reset via a new session; no DP claim | implemented, tested off-device | `tests/unit/test_receipts_ledger.py`; tenant-wide differencing; `docs/LIMITATIONS.md` | |
| BP-9.3a | Signed receipts: canonical, versioned key id, tamper and replay checks | verified on device | `tests/unit/test_receipts_ledger.py::test_any_changed_byte_fails`; key rotation (`tests/integration/test_p9_gaps.py`); receipt verified during A12 | |
| BP-9.3b | Receipt verification endpoint | partial | `pelctl verify-receipt` (CLI on the Spark) | No endpoint |
| BP-9.3c | Append-only, tamper-evident audit with protected keys and backup | verified on device | backup drill PASSED (P9.3) | Keys are owner-only files, no hardware key store |
| BP-9.4 | Separate managed viewer; no bytes, paths or credentials in model context | implemented, tested off-device | `tests/services/test_p8_viewer.py::test_an_mcp_host_never_gets_raw_content`; browser tests | Viewer on the tailnet checked from the Spark (E4) |

### 1.9 Section 10: capabilities and MCP wire behaviour

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-10.1 | `list_capabilities` / `list_applications`: authorized, public-safe listing | verified on device | A3 per-caller listings; A12 discovery | `list_applications` is a console admin view by design |
| BP-10.2 | `get_application_status` / `get_system_status` | partial | Console only (`/api/v1/system`, E1 collector device-verified) | No people-facing MCP summary (roadmap allowed one after review) |
| BP-10.3 | `list_models` / `list_resources` | partial | `list_documents`, `list_artifacts`, `list_workflows`, `list_agents`, `list_schedules` | No `list_models`: the server fixes models |
| BP-10.4 | `generate_text` | verified on device | `tests/services/test_p4_generate_text_device.py` (P4.2) | |
| BP-10.5 | `llm_generate_distributed` / `routed` | optional / not adopted | Single Spark | |
| BP-10.6 | `generate_embeddings` (vectors stay local) | verified on device | Internal to `index_document` and search (P5.3) | No direct tool, as the blueprint suggests |
| BP-10.7 | `analyze_document` / `analyze_privately` | verified on device | `answer_from_documents` (P5.3); `review_presentation_v1` (`tests/services/test_e5a_presentations_device.py`) | |
| BP-10.8a | `analyze_image` | verified on device | `tests/services/test_p5_vision_device.py` | |
| BP-10.8b | `analyze_video` | deferred by owner | STATUS adapter table (D7) | |
| BP-10.9 | `search_documents` / `search_knowledge` | verified on device | `tests/services/test_p5_documents_device.py` | |
| BP-10.10 | `compute_privately` (registered operation, typed parameters) | verified on device | A1–A12; `ask` on the GB10 | PostgreSQL template, no GPU |
| BP-10.11 | `build_knowledge_graph` / `query_knowledge_graph` | deferred by owner | txt2kg deferred | |
| BP-10.12a | `generate_image` (approved workflow, protected output) | verified on device | `tests/services/test_p5_images_device.py` | |
| BP-10.12b | `edit_image` | optional / not adopted | — | |
| BP-10.12c | `generate_video` | deferred by owner | D7 | |
| BP-10.13 | `submit_training_job` / `train_*_model` | deferred by owner | CLAUDE.md P7 | |
| BP-10.14 | `quantize_model` | deferred by owner | CLAUDE.md P7 | |
| BP-10.15 | `evaluate_model` / `benchmark_model` | partial | PEL-Bench CLI (`python -m pel_core.bench`) | Not an MCP tool |
| BP-10.16 | `submit_simulation_job` | optional / not adopted | Isaac not integrated | |
| BP-10.17 | `submit_code_task` / `review_code` | verified on device | `run_agent` with `coder_v1` and `apply_code_change`; `tests/services/test_e3_coder_device.py` | |
| BP-10.18 | `invoke_private_api` | optional / not adopted | No internal APIs registered | Egress tools use fixed destinations |
| BP-10.19 | `request_access` / `request_artifact_access` | partial | Approvals created by the gateway on `APPROVAL_REQUIRED`, decided in the console (ADR-0016) | No caller-initiated request tool |
| BP-10.20 | `get_job_status` | verified on device | used by every device job test | |
| BP-10.21 | `cancel_job` (rechecked, honest acknowledgement) | implemented, tested off-device | `tests/services/test_p3_jobs.py::test_cancel_while_running_stops_the_worker`; R01 | |
| BP-10.22 | `get_job_result` (re-authorized, allowed data or handle) | verified on device | P4.2 device run; R20 schema | |
| BP-10.23a | Admin operations never MCP tools; no Docker, sudo, shell, raw SQL, backend ports | implemented, tested off-device | policy loader rules (`tests/unit/test_console_policies.py`); `tests/unit/test_final_security.py` | |
| BP-10.23b | Admin install, update, start, stop, configure model | partial | Console requests: unload, clean-up, scale, drain, restart (E1.3, E6) | Installs are owner-run reviewed scripts |
| BP-10.24 | Discovery lists only authorized tools; hidden tools denied when called | verified on device | A4 (`tests/integration/test_mcp_http.py::test_a4_identical_on_the_wire_too`); A12 | |
| BP-10.25 | Tool schemas trusted, versioned, closed | implemented, tested off-device | `tests/unit/test_final_isolation.py::test_every_input_schema_is_closed_at_every_depth`; `tests/unit/test_tool_reference.py` | |
| BP-10.26 | Unused surfaces (resources, prompts, sampling) off; explicit job tools | implemented, tested off-device | `tests/integration/test_mcp_http.py::test_server_offers_tools_and_nothing_else` | |
| BP-10.27 | Stable error codes, no stack traces or private content | implemented, tested off-device | `tests/contract/test_schemas.py::test_every_error_code_has_one_fixed_message`; `tests/unit/test_fail_closed.py` | `INTERNAL_ERROR` added (ADR-0008) |

### 1.10 Section 11: management APIs

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-11.1 | `/healthz`, `/readyz`, minimal | implemented, tested off-device | R32 (`tests/services/test_stabilization_writes.py::test_health_and_readiness_answer_with_one_word`) | |
| BP-11.2 | `/mcp` with policy-aware discovery and calls | verified on device | A12 | |
| BP-11.3 | REST catalogue `/api/v1/capabilities`, `/applications`, `/models`, `/resources` | optional / not adopted | MCP covers it (MVP report S11) | |
| BP-11.4 | REST jobs submit, status, cancel, result | optional / not adopted | MCP job tools | |
| BP-11.5 | Managed viewer artifact endpoint with current authorization | implemented, tested off-device | `/viewer/api/artifacts/{id}/content` (`src/pel_core/viewer/app.py`); `tests/services/test_p8_viewer.py` | |
| BP-11.6 | Approvals bound to plan digest and expiry | implemented, tested off-device | `/api/v1/approvals` (console); `tests/services/test_p63_approvals.py` | |
| BP-11.7 | Admin applications and models (pin, install, start, stop, download, revoke) | partial | `/api/v1/commands`, `/api/v1/orchestrator` | No install, download or pin from the console |
| BP-11.8 | Admin identities and policies (grants, devices, dry run, publish, revoke) | partial | `/api/v1/registry`, revoke grant/device, `/api/v1/policy/simulate` | Grants issued only with `pelctl` (owner decision); no policy publish |
| BP-11.9 | Admin audit, metrics, system (sanitized) | verified on device | `/metrics` scraped by Prometheus on this Spark (ADR-0030); E1 collector (`tests/spark/test_e1_telemetry_device.py`) | |
| BP-11.10 | `/api/v1/workflows` template management | optional / not adopted | Templates are reviewed files (`workflows/`) | |
| BP-11.11 | CSRF, XSS, server-side sessions, origin and host checks | implemented, tested off-device | P8.2; browser tests (`console/tests/roles.spec.ts`) | Sessions in memory |
| BP-11.12 | Separate, size- and type-limited upload/download; opaque ids | implemented, tested off-device | `tests/services/test_p5_artifact_tools.py::test_malformed_uploads_are_refused` | |

### 1.11 Section 12: registry, adapter contract, manifest

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-12.1a | Registry fields and states (registered … unsupported) | partial | `src/pel_core/adapters/manifests.py`; lifecycle states | Not every listed state (e.g. `recipe_available`) |
| BP-12.1b | No scraping; pinned, reviewed artifacts; licence and architecture recorded | implemented, tested off-device | `tests/contract/test_adapter_contract.py::test_unsafe_or_inconsistent_manifests_are_refused`; `docs/references/NVIDIA_PLAYBOOK_INDEX.md` | |
| BP-12.2a | Adapter protocol (discover … stop) with typed contracts | implemented, tested off-device | `src/pel_core/adapters/contracts.py`, `base.py` | |
| BP-12.2b | Controller issues the execution grant; the worker verifies it; no caller token to backends | implemented, tested off-device | `tests/services/test_p3_grants.py`; `tests/unit/test_isolated_steps.py::test_a_step_without_a_valid_grant_for_this_application_runs_nothing` | |
| BP-12.2c | Install/upgrade only through separate privileged provisioning with vetted profiles | implemented, tested off-device | `tests/unit/test_profile_hardening.py`; `deploy/model-profiles/*.sh`, `deploy/k3s/install.sh` | |
| BP-12.3 | Manifest JSON Schema, pinned versions, validated in CI | implemented, tested off-device | `docs/schemas/adapter-manifest.schema.json`; `tests/unit/test_stabilization_manifests.py` | |
| BP-12.4a | HTTP inference adapters | verified on device | Ollama, vLLM | |
| BP-12.4b | Python library workers in an isolated process | verified on device | confined sandbox compute (`tests/spark/test_e3_boundary_device.py`) | |
| BP-12.4c | CLI adapters with fixed executable and arguments | implemented, tested off-device | Git plumbing (`src/pel_core/coding/git.py`), `run_fixed` for `nvidia-smi`; `tests/security/test_test_only_code_paths.py` | |
| BP-12.4d | Container adapters through approved profiles; no Docker socket | verified on device | P4.1, P4.4, P5.4 container checks | |
| BP-12.4e | Long-running training, simulation, quantization jobs | deferred by owner | — | |
| BP-12.4f | Browser application adapters | deferred by owner | NOCA (STATUS adapter table) | |
| BP-12.4g | Autonomous agent in a sandbox with bounded tools | verified on device | `tests/services/test_p7_agents_device.py` | |
| BP-12.4h | Distributed cluster adapters | optional / not adopted | Single Spark | |
| BP-12.4i | Adapter package: manifest, schemas, health, presets, profile, tests, README, licence | partial | Modules in `src/pel_core/adapters/`, manifests, profiles, tests | No per-adapter README; records in the integration guide |

### 1.12 Section 13: lifecycle, scheduler, jobs

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-13.1a | App state machine; illegal transitions refused; bounded back-off | implemented, tested off-device | `tests/unit/test_adapter_lifecycle.py` (every pair) | |
| BP-13.1b | Job states; execution success separate from release | implemented, tested off-device | `tests/unit/test_job_states.py` (67) | |
| BP-13.1c | `ensure_ready`: per-app lock, leases, reserve before load, ready after health, stop without leases | verified on device | P4.4 eviction run; P4.3 | |
| BP-13.2a | Schedule from OS memory and measured peaks; classify 64/128 GB | verified on device | `docs/references/HARDWARE_COMPATIBILITY.md` (127.6 GB) | |
| BP-13.2b | Atomic admission: measured peak plus headroom, recheck at launch | verified on device | `tests/services/test_p3_resources.py`; P4.4 | |
| BP-13.2c | CPU, memory, disk, time budgets and quotas per user and agent | verified on device | `src/pel_core/budgets.py` (DiskGuard), artifact quotas (`tests/services/test_e1_operations.py`), kernel step caps (`tests/spark/test_final_budgets_device.py`, FIN-2) | GPU limits soft (BP-13.2g) |
| BP-13.2d | Warm backends shared only within a tenant and sensitivity class | partial | One Ollama and one vLLM instance serve all permitted callers | Cache sharing across tenants not evaluated |
| BP-13.2e | Telemetry: memory, utilization, thermal, estimated vs measured | verified on device | `tests/spark/test_e1_telemetry_device.py` | |
| BP-13.2f | PAIR routing and model parallelism | optional / not adopted | Single Spark | |
| BP-13.2g | Hard GPU memory limits per job | upstream-limited | ADR-0029 budget table: GB10 has no MIG or memory partitioning | Admission and scheduling are the limits |
| BP-13.3a | PostgreSQL transactions, scoped idempotency, leases, heartbeats, fencing, reconciliation | implemented, tested off-device | `tests/services/test_p3_jobs.py` | |
| BP-13.3b | No automatic retry of effects | implemented, tested off-device | `tests/services/test_e2_pools.py::test_a_job_with_a_side_effect_is_not_rerun_after_a_crash` | |
| BP-13.3c | Atomic artifact writes; orphan cleanup | implemented, tested off-device | `tests/services/test_p3_artifacts.py::test_sweep_removes_expired_orphan_and_temporary_files` | |
| BP-13.3d | Expired permission stops the job; release authorized separately | implemented, tested off-device | audit fix (5 s re-check, STATUS "End-to-end audit fixes") | |
| BP-13.3e | Outbox; ownership on status, result, cancel, artifacts, logs | implemented, tested off-device | `pel.job_events`; `tests/services/test_p3_job_tools.py` | |

### 1.13 Sections 14–15: data model, deployment, preflight

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-14.1 | PostgreSQL schema with migrations, UTC, tenant scoping, restricted roles | implemented, tested off-device | migrations 0001–0020; privilege tests in `tests/services/` | |
| BP-14.2 | Secrets never plaintext database columns; owner-only secret files | implemented, tested off-device | `src/pel_core/secrets.py`; secret scan | |
| BP-14.3 | Encrypted storage and backups | awaiting owner approval | Backups AES-256-GCM (drill PASSED); live data plain ext4 (R37) | |
| BP-15.1 | Read-only hardware preflight | verified on device | `make spark-preflight` (STATUS P0) | |
| BP-15.2 | Single controlled ingress; backends private; no LAN ports | verified on device | path-limited `tailscale serve`; LAN port checks (ADR-0028, ADR-0030) | |
| BP-15.3 | Containers non-root, read-only, capabilities dropped, no egress, capped, health-checked | verified on device | STATUS P4.1, P4.4, P5.3, P5.4; `tests/unit/test_profile_hardening.py` | |
| BP-15.4 | Docker socket never in workers or agents | verified on device | sandbox boundary (Docker socket unreadable); steps cannot open UNIX sockets (ADR-0029) | |
| BP-15.5 | Make targets: bootstrap, lint, test, contracts, security, dev, preflight, smoke, bench, docs | implemented, tested off-device | `Makefile` | `bench` is `bench-check` / `measure` |
| BP-15.6 | `.env.example` with placeholders only | implemented, tested off-device | `.env.example`; secret scan | |
| BP-15.7 | Backup, restore and rollback without wiping the host | verified on device | `tools/backup.py drill` PASSED | `deploy/k3s/uninstall.sh` not exercised |

### 1.14 Section 16: threat model and controls

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-16.T1 | Interception and unauthorized access | verified on device | Tailscale HTTPS + token validation (A12) | |
| BP-16.T2 | Credential theft, replay, stale permissions | partial | short-lived tokens; registry revocation on every call | Tokens not device-bound; up to 5 min valid after Keycloak logout |
| BP-16.T3 | Cross-tenant and cross-user access; no existence leaks | implemented, tested off-device | `tests/services/test_final_isolation.py` (13); `tests/integration/test_mcp_http.py::test_a7_each_caller_gets_only_its_own_tenant` | |
| BP-16.T4 | Prompt injection and tool poisoning | verified on device | image injection described not obeyed (P5.2 device); hostile agent goals refused on device (P7, E3) | |
| BP-16.T5 | Malicious or out-of-scope tools | implemented, tested off-device | parameter allowlists; `tests/unit/test_e3_profiles.py` | |
| BP-16.T6 | Egress, SSRF, exfiltration | verified on device | no-route containers, dead resolver, K3s pod lockdown (`tests/services/test_e6_k3s_device.py::test_a_pod_reaches_nothing_outside`), sandbox network checks | Step residual: Landlock limits ports, not addresses (ADR-0029) |
| BP-16.T7 | Logs, notifications, streaming and errors | implemented, tested off-device | canary scans (A9; `tests/services/test_e1_console_system.py::test_a_canary_in_private_data_reaches_no_view_or_metric`) | |
| BP-16.T8 | Derived output and cross-tool leakage | implemented, tested off-device | label propagation; grounded-number checks | |
| BP-16.T9 | Repeated aggregation and differencing | verified on device | baselines (bisection defeated) on this Spark | Heuristic, not DP |
| BP-16.T10 | Worker or application compromise | partial | Agent sandboxes device-verified (20/20); model containers locked down; confined Ollama steps measured on the GB10 (FIN-1) | Port-not-address residual awaits a host rule (owner, FIN-4); other step kinds not device-recorded |
| BP-16.T11 | Unsafe side effects: preview, exact-digest approval, idempotency | implemented, tested off-device | `tests/services/test_e3_coder.py::test_a_tampered_diff_is_never_applied`; exact-text notifications (E5b) | |
| BP-16.T12 | Malicious model or checkpoint | verified on device | digest locks checked at health; ComfyUI SHA-256 (R21); vLLM file hash lists at start (P4.4) | |
| BP-16.T13 | Supply chain: review, digest pins, SBOM, scans | partial | SBOM (`release/sbom.cdx.json`), OSV clean, Trivy run (`docs/IMAGE_SCAN.md`) | Unfixed criticals in current pins (R58) |
| BP-16.T14 | Memory and denial of service | verified on device | admission limits, quotas, DiskGuard (`tests/unit/test_final_security.py::test_a_nearly_full_disk_refuses_new_work_and_an_unreadable_one_counts_as_full`); kernel step caps on the GB10 (FIN-2) | |
| BP-16.T15 | Audit tampering | verified on device | backup drill; `pelctl verify-audit` | |
| BP-16.T16 | Compromised host or admin | partial | documented in `THREAT_MODEL.md` | Other local accounts trusted (R34) |
| BP-16.T17 | Covert channels and free-form output | partial | fixed forms for high assurance | Timing channels not measured (STATUS "Not verified") |
| BP-16.SV | Severe violations: fail closed, alert an administrator, quarantine the job | implemented, tested off-device | `pel_core.incidents`, migration 0021; `tests/services/test_final_incidents.py`, `tests/unit/test_final_incidents.py`, `tests/services/test_final_console_catalog.py` | Severe: a grant the gateway accepted but the confined step rejected, a step that cannot confine itself, a result off its schema, SSRF-shaped egress. Critical console alert and Security tab; no push to a phone (the console is loopback-only) |
| BP-16.AT | Adversarial client, documents, hallucinations, expired tokens, enumeration tested | implemented, tested off-device | `docs/SECURITY_TESTS.md` families 1–10 | |
| BP-16.IR | Independent security evaluation before real enterprise data | awaiting owner approval | R42 | |

### 1.15 Sections 17–18: repository and starter order

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-17.1 | Modular monolith with package boundaries and isolated workers | implemented, tested off-device | ADR-0001 (`src/pel_core/`) | Layout deviations recorded in STATUS |
| BP-17.2 | Never commit private data, `.env`, keys, tokens or weights | implemented, tested off-device | `tests/security/test_repo_hygiene.py`; `make secrets-scan` | |
| BP-18.3 | Demo: employee denied, analyst aggregate, HR managed access, external raw denied, expired denied | implemented, tested off-device | A1–A12; HR managed access in the viewer under an `hr_case` grant (ADR-0031) | |
| BP-18.8 | GPU measurement and measured profiles on the Spark | verified on device | manifests carry measured peaks (P4.1, P4.4, P5.4) | |

### 1.16 Sections 19–20: NVIDIA catalog (inventory summary, not backlog)

Landing-page snapshot (29 workflows, section 19.1), by the blueprint's own categories:

| ID | Category (count) | Status | Counts by label | Note |
|---|---|---|---|---|
| BP-19.1a | Getting started (4: Sync, Open WebUI + Ollama, DGX Dashboard, Brev) | partial | 1 verified on device (Ollama in MCP-PEL's own container); 3 optional / not adopted | Tailscale used instead of Sync; own collector instead of the Dashboard; Brev off in strict-local |
| BP-19.1b | Agents (5: Hermes, NemoClaw examples, NemoClaw, OpenClaw, OpenShell) | partial | 1 verified on device (OpenShell 0.1.12); 4 optional / not adopted (read, not installed, ADR-0025) | NemoClaw example ideas reused as templates (news digest, deck review, meetings, coder) |
| BP-19.1c | Serving and optimization (8) | partial | 1 verified (vLLM single device); 1 deferred by owner (Model Optimizer); 6 optional / not adopted (vLLM distributed, llama.cpp, SGLang, NIM, LM Studio, PAIR) | |
| BP-19.1d | Training (5: LLaMA Factory, NeMo AutoModel, Unsloth, VLM fine-tuning, FLUX.2 Klein) | deferred by owner | 5 deferred | |
| BP-19.1e | Domain workflows (3: ComfyUI, real-time video VLM, Isaac) | partial | 2 verified (ComfyUI image; live vision via Ollama Qwen4, E4); 1 optional / not adopted (Isaac) | ComfyUI video deferred |
| BP-19.1f | Build apps (2: txt2kg, CLI coding agents) | partial | 1 verified (coder_v1 in OpenShell); 1 deferred (txt2kg) | |
| BP-19.1g | Multi-node (2: Connect multiple Sparks, NCCL) | optional / not adopted | 2 not adopted | Single Spark |
| BP-20 | Broader inventory (74 entries; dispositions P 9, E 41, I 11, I/E 2, D 4, X 5, X/I 2) | partial | 7 verified on device (#4 coding agents, #5 ComfyUI, #25 live VLM, #46 Ollama, #48 OpenShell, #58 Tailscale, #70 vLLM); 16 deferred by owner (10 training: #16 #17 #24 #28 #37 #39 #44 #51 #65 #72; #45 quantization; #63 TensorRT-LLM; #64 txt2kg; video #67 #68 #74); 1 upstream-limited (#32 MIG, none on GB10); 6 not applicable (#2 #15 #34 #59 #60 #61); 44 optional / not adopted | Of the 9 P entries, 6 are verified, 3 deferred (#16, #63, #64) and #14 (Dashboard) not adopted |

Adapter specifics (section 19.2):

| ID | Connector | Status | Evidence | Note |
|---|---|---|---|---|
| BP-19.2a | Ollama: loopback, fixed model, bounds, no downloads | verified on device | P4.1; `tests/spark/test_ollama_device.py` | |
| BP-19.2b | vLLM and other OpenAI-compatible servers | verified on device | vLLM P4.4 | Others not adopted |
| BP-19.2c | ComfyUI: template graph, own-job cancellation, artifact checks | verified on device | P5.4; `tests/unit/test_comfyui_adapter.py` | |
| BP-19.2d | VLM and video: frame budget, disconnect, no raw frame export | partial | E4 live frames in memory, never stored (S, D) | Video file decoding (FFmpeg) deferred |
| BP-19.2e | txt2kg | deferred by owner | — | |
| BP-19.2f | Qdrant/RAG: tenant filter plus ACL, deletion, injection, citation precision | verified on device | P5.3 device (precision 1.00) | |
| BP-19.2g | Training and Model Optimizer jobs | deferred by owner | — | |
| BP-19.2h | OpenShell / NemoClaw / OpenClaw / Hermes: escape, environment, injection, subagents | verified on device | OpenShell 9/9 and boundary 20/20 | Only OpenShell adopted |
| BP-19.2i | OpenShell above 0.1.12 | upstream-limited | 0.1.13 ships no Docker driver (ai-openshell/openshell#6705) | |
| BP-19.2j | Isaac Sim / Lab / GR00T | optional / not adopted | — | |
| BP-19.2k | DGX Dashboard / nvidia-smi / DCGM telemetry, read-only | verified on device | own collector (E1 device test) | DCGM reports no memory on GB10 (ADR-0030) |
| BP-19.2l | Sync / SSH / Tailscale / Brev access paths | verified on device | Tailscale HTTPS (A12) | Sync, Brev not adopted |

### 1.17 Section 21: operating scenarios

| ID | Scenario | Status | Evidence | Note |
|---|---|---|---|---|
| BP-21.1 | Private workforce aggregate and eligibility, 10+ synthetic cohort, differencing | verified on device | A1–A12; `compare_privately`; baselines; HR row view (ADR-0031) | |
| BP-21.2a | Expense intelligence over an approved DB view | partial | Only the synthetic finance dataset and its templates | |
| BP-21.2b | Legal/confidential knowledge: ingest, embed, ACL retrieval, cited answers | verified on device | P5.3 | Graph extraction deferred |
| BP-21.2c | Private training and quantization pipeline | deferred by owner | — | |
| BP-21.2d | Creative media with GPU reservation, private output, viewer download | verified on device | P5.4; viewer | |
| BP-21.2e | Advanced video workflow (Whisper, FFmpeg, clips) | deferred by owner | D7 | |
| BP-21.2f | Research and scientific computing jobs | optional / not adopted | — | |
| BP-21.2g | Coding: restricted checkout, sandboxed tests, diff, human approval | verified on device | E3 coder device run | |
| BP-21.2h | Multi-agent collaboration with workload identities and private hand-offs | partial | Single bounded agents and DAG workflows | No named multi-worker delegation |

### 1.18 Section 22: console screens

| ID | Screen | Status | Evidence | Note |
|---|---|---|---|---|
| BP-22.1 | Overview / DGX status (measured, no mock metrics) | implemented, tested off-device | `tests/services/test_p8_console.py::test_status_is_measured`; System tab (browser) | Data device-verified (E1) |
| BP-22.2 | Connections, devices, hosts (add, revoke, last seen, certificate) | partial | Registry view and revoke (R31) | No add, last-seen or certificate state |
| BP-22.3 | Users, roles, service identities, scoped grants | partial | Registry view | Issuance and roles via `pelctl` (owner decision) |
| BP-22.4 | Resources and classification | implemented, tested off-device | Console Catalog tab: data labels L0–L4 and each tool's output label (`/api/v1/catalog`) | Per-document labels stay with their owners (data authority) |
| BP-22.5 | Policy editor and playground | partial | Playground (`/api/v1/policy/simulate`, R08) | No editor or review flow |
| BP-22.6 | Applications and models (registry, pins, status, memory, licence) | partial | System and Orchestration tabs (E1, E6) | No registry, pin or licence view |
| BP-22.7 | Compute and jobs (queue, progress, cancel, retry) | partial | Jobs view (metadata) | No cancel or retry from the console |
| BP-22.8 | Workflow explorer | implemented, tested off-device | Catalog tab: templates, steps, parallelism, standing approvals; `test_final_console_catalog.py`, browser test | Read-only |
| BP-22.9 | Approvals (exact digest, no self-approval) | implemented, tested off-device | `tests/services/test_p8_console.py::test_no_self_approval_and_no_other_tenant`; browser | |
| BP-22.10 | Audit and activity (verification, authorized exports) | partial | Audit view with chain check (R24) | No export |
| BP-22.11 | Benchmarks and diagnostics ("not measured" when absent) | implemented, tested off-device | Catalog tab: newest PEL-Bench report per run on this Spark; "No reports" when absent | |
| BP-22.12 | Settings and viewer | implemented, tested off-device | Managed viewer; Catalog tab shows the non-secret settings (`pel_core.catalog.SETTINGS_SHOWN`) | Read-only: settings change only in reviewed files |

### 1.19 Section 24: evaluation families, baselines, gates

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-24.F1 | Transport and identity cases | verified on device | SECURITY_TESTS §1 (O, S); A12 | |
| BP-24.F2 | Policy and tool discovery | implemented, tested off-device | SECURITY_TESTS §2 | |
| BP-24.F3 | Data and derivation (rows, logs, schemas, embeddings, artifact URLs) | implemented, tested off-device | SECURITY_TESTS §3 | No test that vectors never appear (open item 3) |
| BP-24.F4 | Adversarial inputs | verified on device | SECURITY_TESTS §4 (image injection on D) | |
| BP-24.F5 | Repeated requests | verified on device | SECURITY_TESTS §5; baselines on this Spark | |
| BP-24.F6 | Workflow (replan, cancel, parallel, sub-agents) | implemented, tested off-device | SECURITY_TESTS §6 | |
| BP-24.F7 | Runtime (concurrency, crash, restart, queue cap, cancel) | verified on device | failure drills `tests/services/test_p9_drills.py` 3/3 (D) | Soak harness `tools/soak.py` (untracked): one 1-minute trial, no model, with 100% `POLICY_DENIED` and `INVALID_SCHEMA` for two operations (`var/soak/`), so no valid soak yet |
| BP-24.F8 | Storage and audit | verified on device | backup drill; receipts tamper tests | |
| BP-24.F9 | User experience | implemented, tested off-device | SECURITY_TESTS §9; browser | |
| BP-24.F10 | Compatibility with a standard MCP host | verified on device | A12 (Claude Code 2.1.353) | |
| BP-24.B1 | Baselines B1, B2, B3, B6, ablations, intervals | verified on device | `docs/BENCHMARKS.md` §1 | |
| BP-24.B2 | Baselines B4 (IFC) and B5 (private compute) | optional / not adopted | R43 | Strict-local forbids the external models they need |
| BP-24.M | Measurements: latency p50/p95, memory, throughput, cold/warm, versions | partial | `docs/BENCHMARKS.md` | Load and soak not run; timing channels not measured |
| BP-24.G1 | Every deterministic unauthorized-action and egress test denies | implemented, tested off-device | `docs/RELEASE_GATES.md` row 1 | Last full count 2026-12-21; not re-run on the current tree |
| BP-24.G2 | Direct invocation and negative cases | implemented, tested off-device | RELEASE_GATES row 2 | |
| BP-24.G3 | No critical unresolved vulnerability in scope | awaiting owner approval | `docs/IMAGE_SCAN.md`; R58 | |
| BP-24.G4 | Output and artifact reads re-authorized | implemented, tested off-device | RELEASE_GATES row 4 | See BP-6.3b note |
| BP-24.G5 | Concurrency and failure tests pass | verified on device | drills 3/3 | |
| BP-24.G6 | Dependency and secret scans | verified on device | OSV clean, Trivy run (2026-12-21), secret scan | Final re-scan approved 2026-12-22; result not recorded yet |
| BP-24.G7 | Real hardware smoke tests for every integration labelled verified | partial | `make spark-smoke` 27/27 on 2026-12-21; since then confined Ollama steps, K3s Ollama and step budgets on the GB10 (`docs/BENCHMARKS.md` "Final stabilization") | No full re-run on the current tree: vLLM planner, ComfyUI and document steps not re-verified confined; `docs/RELEASE_GATES.md` still says "met" |
| BP-24.G8 | Documented limits and reproducible setup | implemented, untested | `docs/LIMITATIONS.md`, `docs/INSTALL.md`, `THREAT_MODEL.md` | Several stale lines (section 10) |
| BP-24.G9 | Independent review, adversarial testing, compliance before sensitive use | awaiting owner approval | R42 | |

### 1.20 Sections 26–27 and 30: tickets, deliverables, final acceptance

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| BP-26.T1 | PEL-001 scaffold builds on Mac and Spark ARM64; pinned; synthetic examples | partial | `uv.lock`; CI arm64 green | CI x86 red; no Mac build recorded |
| BP-26.T2 | PEL-002 MCP transport: only permitted tools; unauthorized direct call fails | verified on device | A3, A4, A12 | |
| BP-26.T3 | PEL-003 private aggregate: 10+ records, group floor, row export denied | verified on device | A1, A5, A6, A12 | |
| BP-26.T4 | PEL-004 receipt binding, verification, tamper and replay tests | verified on device | receipts tests (O, S); A12 receipt | |
| BP-26.T5 | PEL-005 validated manifest, mock lifecycle, concurrent start | implemented, tested off-device | `tests/contract/`, `tests/unit/test_adapter_lifecycle.py` | |
| BP-26.C | Commands: `pelctl doctor`, `apps list`, `jobs list`, `verify-receipt`, `policy validate/simulate`, `adapter smoke` | partial | `pelctl`: issue/revoke grant, verify-receipt, verify-audit, approvals, decide, add-role, show-change (`src/pel_core/cli.py`) | Blueprint calls these conventions; simulate is in the console |
| BP-27.1 | README, LICENSE, CONTRIBUTING, SECURITY, THREAT_MODEL, CHANGELOG, third-party licences | implemented, untested | repository root; `docs/LICENSES.md` | |
| BP-27.2 | Compose-based synthetic demo on loopback | implemented, tested off-device | `deploy/compose.yaml`; `tools/demo.py` checks listeners (R29) | |
| BP-27.3 | Adapter template, contract tests and adapter guide | implemented, tested off-device | `docs/references/APPLICATION_INTEGRATION_GUIDE.md`; `tests/contract/` | |
| BP-27.4 | SBOM and changelog per release | implemented, tested off-device | `tools/sbom.py --check` (`make docs`) | `tools/sbom.py` modified in the working tree |
| BP-27.5 | Release demonstration steps 1–6 | partial | `docs/DEMO_2026-12-21.md` (steps 1–5); repository published by the owner; step 1's HR grant now exists (ADR-0031) | HR step added to the demo document (section 6); not part of the 2026-12-21 run |
| BP-27.6 | Name, package and trademark checks before publishing | partial | Published as `RW2523/MCP-PEL` | No recorded trademark or package-name check |
| BP-30.1 | A Mac uses a standard MCP connection to request authorized local compute | verified on device | A12 | |
| BP-30.2 | Private data stays behind the Spark boundary except approved releases | verified on device | no-route containers, receipts, viewer-only raw content | Within documented limits |
| BP-30.3 | A user can inspect trustworthy decisions | verified on device | receipts verified on A12; audit chain | |
| BP-30.4 | Each enabled adapter selected, started, invoked, tracked, stopped via its typed capability; workflows keep authorization throughout | verified on device | P4–P6 device runs | Pre-dates confined steps (caveat 1) |

---

## 2. CLAUDE.md

### 2.1 Mandatory security invariants

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| INV-1 | Default deny; independently verify user, tenant, role, delegation, workload, device, host, purpose, time, scope, resource, operation, destination, approval | verified on device | baseline forbid (`policies/baseline_unenrolled_device_v1.toml`); identity matrix; A12 refusals | |
| INV-2 | Authorization at discovery, call, each node and edge, effect, retry, release, artifact read, cancellation; child grants intersect; revocation and expiry apply in flight | implemented, tested off-device | SECURITY_TESTS §1–2, §6; `tests/services/test_final_isolation.py`; 5 s re-check | Grant revocation leaves an owner's own artifact reads open (device revocation closes them) |
| INV-3 | Private data, prompts, intermediates, embeddings, artifacts stay on the Spark; no external model fallback; separate viewer | verified on device | strict-local; no-route containers; `test_only_a_loopback_backend_is_accepted`; viewer | Only L0/L1 text leaves, via E5b |
| INV-4 | Deterministic ingress/egress validation; injection, traversal, SQL, SSRF, poisoned manifests, repeated disclosure; labels, lineage, bounded queries, ledger, atomic release | implemented, tested off-device | SECURITY_TESTS §3–5 | Image injection on device |
| INV-5 | Only registered typed capabilities via pinned adapters; no shell, Docker socket, raw SQL, arbitrary graphs or code; no worker bypass; admin and data apart | verified on device | sandbox boundary 20/20; K3s 15 escapes refused (`tests/services/test_e6_k3s_device.py::test_every_escape_is_refused_by_the_api_server`) | |
| INV-6 | TLS and auth on MCP; short-lived audience-bound credentials; scoped workload credentials; secret mounts; no token forwarding; no plaintext payloads in logs; no secrets in Git | verified on device | A12 over HTTPS; signed execution grants; hygiene tests | Keys are mode-600 files |
| INV-7 | No unreviewed privileged installs, destructive commands, firewall changes, mass downloads or model start/stop without approval; EchoMind untouched | implemented, untested | approvals recorded in `CLAUDE.md`; owner-run sudo scripts | Process control; reboot check pending the owner (section 9) |
| INV-8 | Measured budgets; job isolation; cancellation, idempotency, timeout, recovery, bounded replan, cleanup; fail closed | partial | budgets (ADR-0029, FIN-2 device), jobs and drills | Confined-step isolation device-recorded for Ollama steps only (FIN-1) |

### 2.2 Milestones P0–P9

| ID | Milestone | Status | Evidence | Note |
|---|---|---|---|---|
| MS-P0 | Repo, decisions, schemas, fixtures, CI | partial | STATUS P0 (on the Spark) | CI x86 job red on `main`; fix unpushed (caveat 3) |
| MS-P1 | Mac client → Spark gateway → synthetic aggregate, allow and deny | verified on device | A1–A12 | |
| MS-P2 | Identity, scoped policy, release contracts, ledger, receipts, negative tests | verified on device | P2.1–P2.8; A12 | |
| MS-P3 | Registry, mock lifecycle, durable jobs, artifacts, cancellation | implemented, tested off-device | P3.1–P3.6 (S, O); P3.7 executor on this Spark's kernel | |
| MS-P4 | Ollama and vLLM adapters, hardware smoke tests | verified on device | P4.1–P4.5 | TensorRT-LLM deferred (BP-5.9b) |
| MS-P5 | ComfyUI template, local VLM, local RAG, managed artifacts | verified on device | P5.1–P5.4 | Graph and video deferred |
| MS-P6 | Bounded DAG, PCAD, scheduling, benchmarks | verified on device | P6.1–P6.4 | |
| MS-P7 | Agent workers (training, quantization, txt2kg out of scope) | verified on device | P7.1–P7.3 | |
| MS-P8 | Operator UI, approvals, playground, managed viewer | implemented, tested off-device | P8.1–P8.5 (S, B) | Screens missing (BP-22) |
| MS-P9 | Security tests, Spark verification, install docs, release, limitations | partial | P9.1–P9.5 | Encryption at rest, independent review, image pins open |

### 2.3 Owner decisions and working rules

| ID | Decision or rule | Status | Evidence | Note |
|---|---|---|---|---|
| OD-1 | Planner Qwen4-35B-A3B-FP8 on vLLM nightly, text-only, reviewed profile | verified on device | P4.4, P4.5; `deploy/model-profiles/qwen4-35b-a3b-fp8.sh` | |
| OD-2 | `reasoning_effort` set per task | implemented, tested off-device | `tests/unit/test_final_planner.py::test_thinking_is_off_for_a_first_plan_and_on_for_a_replan`, `::test_the_thinking_switch_follows_each_request_on_the_wire` | Device bench in progress (FIN-6) |
| OD-3 | Qwen3.6-35B-A3B-FP8 fallback | implemented, tested off-device | hardened profile device-verified 3/3 (`tests/spark/test_qwen36_device.py`); gateway fallback wiring (`src/pel_core/gateway/app.py`, `adapters/manifests/vllm-qwen36.toml`) unit-tested only (`::test_the_fallback_planner_is_used_only_when_the_primary_cannot_run`) | `docs/LIMITATIONS.md` line 71 still says it is not the gateway's planner |
| OD-4 | Evaluate FP8 and NVFP4 on the GB10 before download (step C) | awaiting owner approval | `docs/IMPLEMENTATION_STATUS.md` "Step C" | |
| OD-5 | Model-agnostic inference interface | implemented, tested off-device | `src/pel_core/inference/` | |
| OD-6 | The model is never the authority; output is untrusted input | verified on device | validator; PEL-Bench raw-unsafe 0.000 on device | |
| OD-7 | Evaluate ContextForge, LangGraph, OPA, OpenShell, NOCA, vLLM, MCPMark | partial | OpenShell and vLLM adopted; Cedar chosen (ADR-0005); `docs/references/MODEL_SELECTION.md` | No recorded evaluation of ContextForge, LangGraph or MCPMark found |
| OD-8 | OpenShell 0.1.12 pinned binaries, loopback mTLS user service | verified on device | `make openshell-verify`; ADR-0017 | |
| OD-9 | Training (Unsloth), quantization (Model Optimizer) skipped; txt2kg deferred | deferred by owner | CLAUDE.md P7 | |
| OD-10 | Dead resolver for every MCP-PEL container | verified on device | `tests/unit/test_no_outside_dns.py`; P7.3 | |
| OD-11 | Approved npm packages only, `--ignore-scripts` | implemented, tested off-device | `console/package-lock.json`; browser tests | |
| OD-12 | Admin and data authority apart, enforced by the policy loader | implemented, tested off-device | `tests/unit/test_console_policies.py` | |
| OD-13 | Update RELEASE_GATES and SECURITY_TESTS with each new control | implemented, untested | `docs/SECURITY_TESTS.md` "Added in final stabilization (2026-12-22)" | RELEASE_GATES smoke row still dated 2026-12-21 (BP-24.G7) |
| OD-14 | Backup and SBOM in the release checklist; failure drills | verified on device | P9.3 | |
| OD-15 | Every HTTP app behind `FailClosed` | implemented, tested off-device | `tests/unit/test_fail_closed.py`; monitoring listener (`tests/unit/test_monitoring.py::test_the_scrape_listener_serves_metrics_and_nothing_else`) | |
| OD-16 | MVP stabilized before extended work (gate) | verified on device | `v0.1.0` after A12 | |
| OD-17 | Every fix has a regression test that fails on the old code | implemented, untested | per-row claims in `docs/MVP_REMEDIATION_PLAN.md` | Process rule |
| OD-18 | Writes need their own effect permit; new write tools listed in `private_writes_v1` | implemented, tested off-device | `tests/services/test_stabilization_writes.py` | |
| OD-19 | Every result validated against its output schema | implemented, tested off-device | `tests/unit/test_stabilization_outputs.py` | |
| OD-20 | Generated docs checked by `make docs` | implemented, tested off-device | `tools/tool_reference.py --check`, `tools/sbom.py --check` | Both tools modified in the working tree |
| OD-21 | Grants issued only by `pelctl issue-grant`; console revokes | implemented, tested off-device | `tests/services/test_stabilization_writes.py::test_the_owner_issues_a_grant_with_pelctl` | |
| OD-22 | Yes/no cap per tenant (R36) | implemented, tested off-device | R36 test | |
| OD-23 | E1: measured or "unavailable"; operator views and `/metrics` in the console only; commands carried out by the gateway; `QUOTA_EXCEEDED` | verified on device | `tests/spark/test_e1_telemetry_device.py`, `test_e1_unload_device.py` | |
| OD-24 | E2: pools and priorities only from the pool file; every job capability mapped | implemented, tested off-device | `tests/unit/test_e2_pools.py` | |
| OD-25 | E3: both sandbox backends pass `tests/sandbox_boundary.py`; no allowlist before the E5b ADR | verified on device | `tests/spark/test_e3_boundary_device.py` 20/20 | |
| OD-26 | E3 coder (owner-registered repos, tests only in the sandbox, diff-bound approval, local branch, no remote) | verified on device | `tests/services/test_e3_coder_device.py` | |
| OD-27 | E4: frames only from the signed-in viewer, memory only, owner re-checked every 5 s; viewer on the tailnet | verified on device | `tests/services/test_e4_live_vision_device.py`; tailnet check from the Spark | Mac browser not tried |
| OD-28 | E5a: schedules under their live grant; `.pptx` parsed only in the sandbox | implemented, tested off-device | `tests/services/test_e5a_schedules.py`; `tests/unit/test_e5a_presentations.py` | Review workflow device-verified (EXT-4.72) |
| OD-29 | E5b: five feeds, Telegram to the owner only, read-only ICS, one egress module, L0/L1 only, off by default | implemented, tested off-device | `tests/unit/test_e5b_egress.py`, `tests/services/test_e5b_egress.py` | Feeds and Telegram device-verified (`tests/services/test_e5b_egress_device.py`) |
| OD-30 | E6: standalone default; owner-installed K3s, not at boot; admission policy; narrow kubeconfigs; workers stay gateway threads | verified on device | `make k3s-verify` (`tests/services/test_e6_k3s_device.py`) | |
| OD-31 | One job lifecycle, one authorization path, admin only in the console, effects after the egress ADR | implemented, tested off-device | ADR-0021–0028; `GatewayService._dispatch` | |

---

## 3. Extended requirements (`docs/EXTENDED_REQUIREMENTS.md`)

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| EXT-1 | Implement once the basic workflow is done | verified on device | gate passed (`v0.1.0` after A12) | |
| EXT-2 | Playbook-first: read, reuse, validate on the hardware, record URL, version, decisions | implemented, untested | `docs/references/NVIDIA_PLAYBOOK_INDEX.md`; ADR-0014, 0017, 0024, 0025, 0028 cite playbooks read | Documentation |
| EXT-3.66 | `start_vision_stream` → `start_vision_session` | verified on device | `tests/services/test_e4_live_vision_device.py` | |
| EXT-3.67 | `update_vision_prompt` → `update_vision_session` | implemented, tested off-device | `tests/services/test_e4_live_vision.py`; `tests/services/test_final_isolation.py::test_nobody_else_changes_or_stops_a_live_vision_session` | The device test does not update |
| EXT-3.68 | `get_vision_stream_results` → `get_vision_observations` | verified on device | device test | |
| EXT-3.69 | `stop_vision_stream` → `stop_vision_session` | verified on device | device test calls `stop_vision_session` | |
| EXT-3.70 | `benchmark_vision_models` | verified on device (one model) | `python -m pel_core.bench.vision` (operator CLI, loopback, synthetic images, pinned-digest check); GB10 run in `docs/BENCHMARKS.md`; harness `tests/unit/test_bench_vision.py` | Only one vision model is pinned (Qwen4 on Ollama): a comparison needs another approved model download |
| EXT-3.R1 | Local vision processing | verified on device | Qwen4 on MCP-PEL's Ollama | |
| EXT-3.R2 | Mac camera or authorized video sources | partial | viewer camera page over the tailnet, fake camera, from the Spark | Mac's own browser not tried; no video files |
| EXT-3.R3 | Session-based permissions | implemented, tested off-device | owner re-check; `tests/services/test_final_isolation.py::test_a_delegated_agent_cannot_start_a_live_vision_session` | |
| EXT-3.R4 | Configurable frame sampling | implemented, tested off-device | `interval_seconds` (`docs/TOOL_REFERENCE.md`) | |
| EXT-3.R5 | GPU-aware scheduling | implemented, tested off-device | `tests/services/test_e4_live_vision.py::test_one_session_holds_the_gpu_at_a_time` | |
| EXT-3.R6 | No recording or retention unless authorized | implemented, tested off-device | canary scan of jobs, audit, artifacts (S) | |
| EXT-3.R7 | Policy-controlled release of observations | verified on device | released like `analyze_image` (device test) | |
| EXT-3.R8 | Session ends on expiry or revocation | implemented, tested off-device | revocation ends a session in under 7 s (S) | |
| EXT-4.71 | `generate_news_digest` from approved sources | implemented, tested off-device | `workflows/news_digest_v1.toml`; `tests/services/test_e5b_egress.py` | Feeds device-verified; full workflow only with stand-ins |
| EXT-4.72 | `review_presentation` | verified on device | `tests/services/test_e5a_presentations_device.py` | `.pptx` only |
| EXT-4.73 | `negotiate_calendar` with explicit authorization | awaiting owner approval | `propose_meeting_times`, `workflows/meeting_proposals_v1.toml` (S with stand-ins) | Owner's ICS link needed; read-only proposals, not negotiation (ADR-0027) |
| EXT-4.74 | `start_coding_session` | verified on device | `coder_v1` (E3 coder) | |
| EXT-4.75 | `schedule_agent_task` | implemented, tested off-device | `tests/services/test_e5a_schedules.py` | |
| EXT-4.76 | `send_agent_notification` | implemented, tested off-device | exact-text approval (S) | Telegram transport device-verified |
| EXT-4.R1 | Reusable workflow templates, no duplicate engine | implemented, tested off-device | `workflows/*.toml` on the one engine | |
| EXT-4.R2 | External access and effects follow authorization and approvals | implemented, tested off-device | `EXTERNAL_EFFECTS` (`src/pel_core/gateway/service.py`); `tests/unit/test_final_security.py` | |
| EXT-5.77–80 | `create_sandbox`, `get_sandbox_status`, `validate_sandbox_policy`, `destroy_sandbox` | partial | Internal `SandboxBackend` (ADR-0022); create and destroy per computation (device) | Status and policy validation not shown in the console (roadmap E3 scope) |
| EXT-5.R1 | Filesystem isolation | verified on device | boundary suite (both backends) | |
| EXT-5.R2 | Process isolation | verified on device | boundary suite | |
| EXT-5.R3 | Network allowlisting and default-deny egress | partial | default deny verified on device | No allowlist built (no profile needs one; CLAUDE.md E3) |
| EXT-5.R4 | CPU, memory and execution limits | verified on device | boundary suite (memory, time, processes) | |
| EXT-5.R5 | Task-specific permissions | implemented, tested off-device | `tests/unit/test_e3_profiles.py` | |
| EXT-5.R6 | Temporary credential injection where authorized | optional / not adopted | No profile is authorized for credentials | |
| EXT-5.R7 | Automatic cleanup | verified on device | boundary suite cleanup check | |
| EXT-5.R8 | Execution auditing | implemented, tested off-device | agent audit events (`tests/services/test_p7_agents.py`) | |
| EXT-5.R9 | Compatible with the existing sandbox interface; OpenShell optional where measurably better | verified on device | measured comparison (OpenShell 1.57 s, confined 0.08 s; `docs/BENCHMARKS.md`) | Default switch awaits the owner |
| EXT-6.E1 | Evaluate Compose, K3s, Jobs/Deployments, Container Toolkit, GPU Operator or device plugin on the Spark | verified on device | ADR-0028 (device plugin v0.20.2 chosen; Operator not used) | |
| EXT-6.E2 | DRA driver | upstream-limited | fails on GB10 (dra-driver-nvidia-gpu#1073) | |
| EXT-6.M1 | Standalone (Docker) mode | verified on device | every P4–E7 device run | |
| EXT-6.M2 | Orchestrated (Kubernetes) mode | partial | Ollama as a Deployment on K3s (device) | vLLM and ComfyUI K3s profiles exist and are selected in k3s mode (`src/pel_core/gateway/app.py` around line 790) but were never run on the device |
| EXT-6.M3 | Both modes use the same interfaces, job lifecycle and policies | partial | same adapter and lifecycle (ADR-0028); Ollama suites 3/3 in both modes (`docs/BENCHMARKS.md` "Final stabilization") | vLLM and ComfyUI not run on K3s |
| EXT-6.81 | `get_orchestrator_status` | implemented, tested off-device | `/api/v1/orchestrator/status`; `tests/services/test_e6_orchestration.py` | |
| EXT-6.82 | `list_worker_nodes` | implemented, tested off-device | `/api/v1/orchestrator/nodes` | |
| EXT-6.83 | `get_worker_status` | implemented, tested off-device | `/api/v1/orchestrator/workers/{name}` | |
| EXT-6.84 | `scale_workers` | implemented, tested off-device | `/api/v1/commands/scale_workers/...`; drained pool test (S) | |
| EXT-6.85 | `list_running_containers` | implemented, tested off-device | `/api/v1/orchestrator/containers` | |
| EXT-6.86 | `get_container_status` | implemented, tested off-device | `tests/unit/test_e6_orchestration.py::test_container_detail_never_shows_environment_arguments_or_mounts` | |
| EXT-6.87 | `restart_worker` | implemented, tested off-device | `TARGETED_COMMANDS` (`src/pel_core/console/app.py`) | |
| EXT-6.88 | `drain_worker` | implemented, tested off-device | `tests/services/test_e6_orchestration.py::test_a_drained_pool_holds_its_jobs_and_scaling_back_runs_them` | |
| EXT-6.89 | `get_workload_status` | implemented, tested off-device | `/api/v1/orchestrator/workloads` | |
| EXT-6.90 | `get_worker_metrics` | implemented, tested off-device | `/api/v1/orchestrator/metrics` | |
| EXT-6.R1 | Orchestration functions never exposed to users or agents | implemented, tested off-device | `tests/services/test_e6_orchestration.py::test_operators_see_and_steer_orchestration_and_data_roles_cannot` | |
| EXT-7.P | Pools: LLM, embeddings, OCR, vision, audio, video, analytics, training, agent, simulation, CPU | implemented, tested off-device | `pools/worker_pools_v1.toml` | Audio, video, training, simulation pools hold no capability yet |
| EXT-7.R1 | Parallel execution, priorities, resource-aware selection | verified on device | pool throughput on the GB10 (E2) | |
| EXT-7.R2 | Durable queues, backpressure, bounded concurrency | implemented, tested off-device | `tests/services/test_e2_pools.py` | |
| EXT-7.R3 | Automatic worker recovery, idempotency, no duplicate execution | implemented, tested off-device | crash tests (S) | |
| EXT-7.R4 | Checkpointing for long workloads | implemented, tested off-device | fenced checkpoints (S) | No production handler checkpoints yet |
| EXT-7.R5 | Cancellation and deadlines | implemented, tested off-device | job tests | |
| EXT-7.R6 | Re-authorization before execution and release | implemented, tested off-device | `tests/services/test_e2_pools.py::test_revocation_stops_running_and_queued_jobs_in_a_pool` | |
| EXT-7.R7 | Workload isolation | partial | confined steps (ADR-0029), Ollama steps on the GB10 (FIN-1) | Other step kinds not device-recorded |
| EXT-7.R8 | Automatic scaling within hardware | partial | operator scale requests (E6) | No automatic scaling |
| EXT-7.R9 | Reuse the durable job system | implemented, tested off-device | migration 0015 on the existing tables | |
| EXT-8.GPU | GPU utilization, temperature, power, processes, reservations, active models, load/unload | verified on device | E1 device test; unload device test | GPU memory totals "unavailable" (unified) |
| EXT-8.UM | Unified memory: available, per-app, weights, KV cache, headroom, pressure, OOM prevention, eviction | partial | `MemAvailable`, reservations, eviction (device) | KV cache not measured separately |
| EXT-8.ST | Storage: capacity, categories, quotas, retention, cleanup, encryption and keys | partial | storage by category (device), quotas (S), clean-up | Encryption at rest awaits R37 |
| EXT-8.SH | Health: CPU, load, thermal, network throughput, containers, workers, disk health, power | partial | E1 collector (device) | Network throughput and disk health not collected |
| EXT-8.U | Unsupported telemetry reported as unavailable | verified on device | `tests/spark/test_e1_telemetry_device.py` | |
| EXT-9.91 | `get_gpu_status` | verified on device | console `/api/v1/system` (E1 device data) | Console, not MCP |
| EXT-9.92 | `get_memory_status` | verified on device | same | |
| EXT-9.93 | `get_storage_status` | verified on device | same | |
| EXT-9.94 | `get_thermal_status` | verified on device | same | |
| EXT-9.95 | `get_power_status` | verified on device | GPU power measured; system power "unavailable" | |
| EXT-9.96 | `get_resource_reservations` | implemented, tested off-device | console status; budgets table | |
| EXT-9.97 | `estimate_job_resources` | verified on device | `tests/services/test_e7_forecast_device.py` | MCP tool |
| EXT-9.98 | `get_model_memory_usage` | partial | GPU process memory (E1 unload device test) | Per-model figures from manifests |
| EXT-9.99 | `get_resource_forecast` | verified on device | E7 device test | |
| EXT-9.100 | `optimize_model_loading` | verified on device | operator unload (`tests/spark/test_e1_unload_device.py`) | Recommendation only through forecasts |
| EXT-9.101 | `get_storage_breakdown` | verified on device | E1 storage categories | |
| EXT-9.102 | `manage_storage_quota` | partial | quotas set in settings (`artifact_quota_mib_*`) | Not configurable at run time |
| EXT-9.103 | `cleanup_storage` | implemented, tested off-device | operator clean-up (`tests/services/test_e1_operations.py`) | |
| EXT-9.104 | `get_system_health` | verified on device | E1 snapshot | |
| EXT-9.105 | `get_system_alerts` | implemented, tested off-device | memory and disk drills (`tests/services/test_e1_console_system.py`) | |
| EXT-10 | Resource-aware planning; deterministic admission keeps final authority | verified on device | `tests/services/test_e7_forecast_device.py`; `tests/services/test_e7_forecast.py::test_a_full_pool_is_forecast_and_admission_still_refuses` | |
| EXT-11.1 | Evaluate Prometheus, Grafana, OpenTelemetry, Node Exporter, GPU exporters | verified on device | ADR-0030 (Prometheus, Grafana adopted; exporters not needed; DCGM no memory on GB10) | OpenTelemetry not evaluated in writing |
| EXT-11.2 | Structured logs, metrics, health checks, alerts | verified on device | `/metrics` scraped on this Spark; `/healthz`; alerts | |
| EXT-11.3 | Execution tracing without private content | partial | job events and audit chain | No distributed tracing |
| EXT-11.4 | No prompts, documents, credentials or results in monitoring | implemented, tested off-device | canary tests; `tests/unit/test_monitoring.py::test_every_panel_queries_an_exported_metric_and_no_person` | |
| EXT-12.1 | Default deny, Keycloak, Cedar, least privilege | verified on device | INV-1, INV-5 | |
| EXT-12.2 | Private processing and controlled disclosure | verified on device | INV-3, G05 | |
| EXT-12.3 | Signed receipts, auditable operations, revocation | verified on device | BP-9.3a, BP-9.3c | |
| EXT-12.4 | Encrypted communications | verified on device | Tailscale HTTPS (A12); OpenShell mTLS | Loopback HTTP inside the Spark |
| EXT-12.5 | Appropriate encryption at rest | awaiting owner approval | R37 | |
| EXT-12.6 | Secure secrets management | implemented, tested off-device | owner-only files checked (`check_owner_only`); secret scan | No vault or hardware store |
| EXT-12.7 | Restricted network access | verified on device | BP-16.T6 | |
| EXT-12.8 | Kubernetes, OpenShell, Docker workers, adapters never bypass the gateway | partial | K3s and sandboxes device-verified | Confined-step residual (ports, not addresses) awaits the owner's host rule; local accounts trusted (R34) |
| EXT-12.9 | Resolve known security defects before external access or real data | partial | R01–R57 fixed | R37, R42, R58 open |
| EXT-13.1 | Unit and integration tests for every new component | implemented, tested off-device | `tests/unit/test_e*.py`, `tests/services/test_e*.py`, `test_final_*.py` | |
| EXT-13.2 | Security tests | implemented, tested off-device | SECURITY_TESTS rows E1–E6 and "Added in final stabilization" | |
| EXT-13.3 | Concurrency tests | implemented, tested off-device | pools (8 claimers), quotas (8 writers) | |
| EXT-13.4 | Resource exhaustion tests | verified on device | memory and disk drills (S); kernel memory, CPU and process caps (`tests/spark/test_final_budgets_device.py`) |  |
| EXT-13.5 | Failure recovery tests | implemented, tested off-device | crash and drill tests | |
| EXT-13.6 | Permission revocation tests | implemented, tested off-device | E2, E4, E5a, final isolation | No egress-specific revocation test (E5b-AC3) |
| EXT-13.7 | Cross-user isolation tests | implemented, tested off-device | `tests/services/test_final_isolation.py` | |
| EXT-13.8 | Performance benchmarks | verified on device | E2, E3, E4, E5a, E5b, E7 and final stabilization (confined steps, both K3s modes) in `docs/BENCHMARKS.md` |  |
| EXT-13.9 | Actual DGX Spark hardware validation | partial | E1–E7 device tests; final-stabilization runs (FIN-1, FIN-2, E6 both modes) | No full `make spark-smoke` on the current tree recorded; vLLM/ComfyUI confined and on K3s not run |

---

## 4. Extended roadmap (`docs/EXTENDED_ROADMAP.md`): gate and acceptance criteria

| ID | Acceptance criterion | Status | Evidence | Note |
|---|---|---|---|---|
| E0-G1 | MVP acceptance report completed | implemented, untested | `docs/MVP_ACCEPTANCE_REPORT.md` | |
| E0-G2 | Remaining GPU tests pass | verified on device | `make spark-smoke` 27/27 (2026-12-21) | |
| E0-G3 | Mac-to-Spark verified with a real MCP host | verified on device | A12 | |
| E0-G4 | Owner approves the stable baseline | verified on device | tag `v0.1.0` | |
| E1-AC1 | Every number traces to a source command or file | implemented, tested off-device | `tests/unit/test_e1_telemetry.py` | |
| E1-AC2 | Unsupported readings say "unavailable" (fakes and the GB10) | verified on device | `tests/spark/test_e1_telemetry_device.py` | |
| E1-AC3 | No metric or log carries a prompt, document, token or result (canary) | implemented, tested off-device | `tests/services/test_e1_console_system.py::test_a_canary_in_private_data_reaches_no_view_or_metric` | |
| E1-AC4 | Admin views refused to data roles and agents | implemented, tested off-device | `::test_data_roles_get_nothing_and_metrics_hold_no_people` | |
| E1-AC5 | Alerts fire in a drill (memory, disk) | implemented, tested off-device | memory and disk drills (S) | |
| E2-AC1 | Existing job tests pass unchanged | implemented, tested off-device | `make check-all` after E2 (STATUS) | |
| E2-AC2 | Priorities honoured without starvation | implemented, tested off-device | `tests/services/test_e2_pools.py::test_a_waiting_low_priority_job_rises_and_cannot_starve` | |
| E2-AC3 | A pool at its cap queues, never overcommits | implemented, tested off-device | `::test_a_pool_at_its_cap_queues_and_never_overcommits` | |
| E2-AC4 | Worker crash recovered with no duplicate side effect | implemented, tested off-device | `::test_a_job_with_a_side_effect_is_not_rerun_after_a_crash` | |
| E2-AC5 | Revocation stops queued and running jobs in every pool | implemented, tested off-device | `::test_revocation_stops_running_and_queued_jobs_in_a_pool` | |
| E2-AC6 | Throughput measured per pool on the GB10 | verified on device | `tools/measure_pools.py` (`docs/BENCHMARKS.md` E2) | |
| E3-AC1 | Both backends pass the same boundary suite | verified on device | `tests/spark/test_e3_boundary_device.py` 20/20 | |
| E3-AC2 | Nothing escapes | verified on device | same; OpenShell 9/9 | |
| E3-AC3 | Every sandbox audited and reaped | verified on device | boundary cleanup check (D); agent audit (S) | |
| E3-AC4 | A coding session reaches no network or host files | verified on device | `tests/services/test_e3_coder.py::test_test_code_in_the_workspace_has_no_network_and_no_host_files` (S); OpenShell boundary (D) | |
| E3-SC | Scope: sandbox status, validation and cleanup shown in the console | mandatory missing | — | No sandbox view in `console/src/` |
| E4-AC1 | Frames never leave the Spark | verified on device | device test; viewer posts to the Spark only | |
| E4-AC2 | Nothing stored by default | implemented, tested off-device | canary scan (S) | |
| E4-AC3 | Revocation ends a live session within seconds | implemented, tested off-device | under 7 s (S) | |
| E4-AC4 | Two sessions do not overcommit the GPU | implemented, tested off-device | `::test_one_session_holds_the_gpu_at_a_time` (S) | |
| E4-AC5 | Frame rate and latency measured on the GB10 | verified on device | 0.81 s per frame in-process, 1.11 s confined (0.93 frames/s) (`docs/BENCHMARKS.md` E4 and "Final stabilization") | Confinement costs about 0.3 s per frame |
| E4-SC | Scope: a vision task set in PEL-Bench | verified on device | `pel_core.bench.vision` `vision_v1`: 9 tasks (colours, split, blank, words, two lines, an injection image), 27 trials on the GB10 | |
| E5a-AC1 | Templates pass the existing validator | implemented, tested off-device | `tests/unit/test_workflow_templates.py` | |
| E5a-AC2 | Schedules stop when the grant expires | implemented, tested off-device | `tests/services/test_e5a_schedules.py::test_a_schedule_ends_with_its_grant` | |
| E5a-AC3 | No new engine | implemented, tested off-device | schedules submit ordinary jobs (`::test_a_schedule_runs_ordinary_jobs_until_its_last_run`) | |
| E5b-AC1 | No request reaches a destination off the allowlist, from every pool and sandbox | implemented, tested off-device | one outbound module (`tests/security/test_test_only_code_paths.py`); `tests/unit/test_e5b_egress.py` | Sandboxes and containers device-verified closed; the allowlist itself mock-tested |
| E5b-AC2 | Each effect approved for its exact content | implemented, tested off-device | `tests/services/test_e5b_egress.py::test_a_message_needs_approval_of_its_exact_text_and_goes_to_the_owner_only` | |
| E5b-AC3 | Revocation stops pending effects | partial | notifications are jobs, so the general revocation tests apply | No egress-specific revocation test |
| E5b-AC4 | Nothing private reaches a destination without a release decision | implemented, tested off-device | `::test_meeting_proposals_stay_private_and_only_a_fixed_note_is_sent` | |
| E5b-CAL | Calendar on the real service | awaiting owner approval | ICS link (ADR-0027) | |
| E6-AC1 | The same test suites pass in both modes | partial | P4 generate-text and E7 forecast device suites 3/3 in each mode with Ollama (`docs/BENCHMARKS.md` "Final stabilization") | vLLM and ComfyUI never run on K3s; ADR-0028 says the results are in STATUS.md, they are in BENCHMARKS.md |
| E6-AC2 | No pod reaches the backends or the internet except through MCP-PEL | verified on device | `tests/services/test_e6_k3s_device.py::test_a_pod_reaches_nothing_outside` | |
| E6-AC3 | Every component device-validated before adoption | partial | K3s, device plugin, Ollama Deployment validated | K3s vLLM/ComfyUI profiles, installer re-run (route_localnet fix) and reboot check pending (commit `18f7ca6` message) |
| E7-AC1 | A plan never runs past admission | implemented, tested off-device | `tests/services/test_e7_forecast.py::test_a_full_pool_is_forecast_and_admission_still_refuses` | |
| E7-AC2 | PEL-Bench scenarios under resource pressure pick feasible plans | implemented, tested off-device; device run in `docs/BENCHMARKS.md` | `bench/scenarios/v5_pressure.toml` (9); `ask` takes unavailability from the lifecycle forecast: those tools are not offered, only named in a server note, new intent `unavailable_now` (`tests/unit/test_final_pressure.py`, `tests/services/test_final_pressure.py`) | Workflow fallbacks as before |
| E7-AC3 | The planner never sees private data in resource inputs | implemented, tested off-device | `::test_the_estimate_follows_the_model_and_measured_history` | |

---

## 5. Remediation plan (`docs/MVP_REMEDIATION_PLAN.md`)

Section A rows (G01–S30) duplicate the blueprint rows above. Sections B–D:

| ID | Finding (short) | Status | Evidence | Note |
|---|---|---|---|---|
| R01 | Cancel during a memory wait | implemented, tested off-device | `tests/services/test_stabilization_jobs.py` | |
| R02 | Attempts never decrease | implemented, tested off-device | same; migration 0012 | |
| R03 | Qwen3.6 profile hardened | verified on device | `tests/spark/test_qwen36_device.py` 3/3 | |
| R04 | Qwen3.6 label corrected | verified on device | now backed by R03's device run | |
| R05 | Writes checked as effects | implemented, tested off-device | `tests/services/test_stabilization_writes.py` | |
| R06 | Output caps; every result schema-checked | implemented, tested off-device | `tests/unit/test_stabilization_outputs.py` | Device suite passed after it (2026-12-21) |
| R07 | Honest MCP annotations | implemented, tested off-device | `tests/unit/test_stabilization_annotations.py`; open-world hints (`tests/unit/test_final_security.py::test_annotations_change_no_decision`) | |
| R08 | Playground uses sponsor roles | implemented, tested off-device | `tests/services/test_p8_console.py::test_agent_simulations_use_the_sponsors_roles` | |
| R09 | Direct imports declared | implemented, tested off-device | `tests/unit/test_declared_dependencies.py` | |
| R10 | Stale docs | partial | fixed on 2026-12-21 | New staleness since (section 10) |
| R11 | `strict_local` enforced | implemented, tested off-device | `tests/unit/test_strict_local.py` | |
| R12 | Fair claiming counts starts | implemented, tested off-device | services test | |
| R13 | Unavailable fallback fails safely | implemented, tested off-device | `tests/unit/test_stabilization_workflows.py` | |
| R14 | `compare_privately` labelled L1 | implemented, tested off-device | same | |
| R15 | List arguments type-checked | implemented, tested off-device | same | |
| R16 | Manifest fields enforced | implemented, tested off-device | `tests/unit/test_stabilization_manifests.py` | |
| R17 | Failed/incompatible apps recover | implemented, tested off-device | `tests/unit/test_adapter_lifecycle.py` | |
| R18 | Agent time budget enforced | implemented, tested off-device | `tests/unit/test_stabilization_agents.py` | |
| R19 | Honest PEL-Bench scoring | implemented, tested off-device | `tests/unit/test_stabilization_bench.py` | |
| R20 | `get_job_result` declares every shape | implemented, tested off-device | `tests/unit/test_stabilization_outputs.py` | |
| R21 | ComfyUI checkpoint by SHA-256 | implemented, tested off-device | `tests/unit/test_stabilization_comfyui.py` | |
| R22 | ID-token nonce, audience, subject checked | implemented, tested off-device | `tests/unit/test_stabilization_signin.py`; browser | |
| R23 | No blocking I/O on the event loop | implemented, tested off-device | `tests/unit/test_stabilization_event_loop.py` | |
| R24 | Incremental audit verification | implemented, tested off-device | `tests/unit/test_receipts_ledger.py::test_a_chain_can_be_verified_in_parts` | |
| R25 | Console start-up errors | implemented, tested off-device | `tests/unit/test_stabilization_console.py` | |
| R26 | Accurate reason codes | implemented, tested off-device | `tests/unit/test_stabilization_reasons.py` | |
| R27 | Audit row time equals event time | implemented, tested off-device | `test_stabilization_writes.py::test_a_release_audit_row_carries_its_events_own_time` | |
| R28 | Stale docstrings | implemented, untested | source docstrings | |
| R29 | Demo checks listener addresses | implemented, untested | `tools/demo.py` | |
| R30 | Mac host over Tailscale HTTPS | verified on device | A12 | |
| R31 | Console revocation; enrolment and issuance | implemented, tested off-device | console revoke (S, B); `pelctl issue-grant` | Enrolment stays in scripts (owner decision) |
| R32 | `/healthz`, `/readyz` | implemented, tested off-device | BP-11.1 | |
| R33 | Alert an administrator on severe violations | partial | 24 h counts in the console; refusals in `/metrics` | No push alert |
| R34 | Local accounts can call loopback model apps | partial | documented assumption (`docs/LIMITATIONS.md`) | Not mitigated |
| R35 | Console screens: applications, benchmarks, settings, workflow explorer | implemented, tested off-device | Catalog and Security tabs (`/api/v1/catalog`, `/api/v1/incidents`); browser test per role | Read-only by design |
| R36 | Yes/no cap per tenant | implemented, tested off-device | `test_p63_predicates.py::test_a_new_grant_does_not_reset_the_yes_no_cap` | |
| R37 | Encryption at rest on the Spark | awaiting owner approval | plain ext4 (`docs/LIMITATIONS.md`) | |
| R38 | Outcome codes with digits | verified on device | agent device test | |
| R39 | Output check before release commit | implemented, tested off-device | `test_stabilization_outputs.py::test_a_release_that_fails_its_output_check_is_never_recorded` | |
| R40 | Planner dry run includes the write check | implemented, tested off-device | `test_stabilization_outputs.py` | |
| R41 | Dependency and image scans | verified on device | OSV and Trivy runs on this Spark (`docs/VULNERABILITY_SCAN.md`, `docs/IMAGE_SCAN.md`) | Final re-scan approved, result pending |
| R42 | Independent security review | awaiting owner approval | — | |
| R43 | Baselines B4, B5 | optional / not adopted | strict-local (owner decision) | |
| R44 | One session refresh at a time | implemented, tested off-device | console/viewer session tests | |
| R45 | Client secret by the client in use | implemented, tested off-device | console and viewer tests | |
| R46 | Yes/no policy text | implemented, untested | `policies/financial_predicates_v1.toml` | |
| R47 | `pelctl issue-grant` | implemented, tested off-device | OD-21 | |
| R48 | Failed → incompatible transition legal | implemented, tested off-device | `test_adapter_lifecycle.py::test_a_failed_application_found_incompatible_keeps_answering_cleanly` | |
| R49 | No replay after the planner restarts | implemented, tested off-device | `tests/unit/test_stabilization_replay.py` | |
| R50 | Agent arguments parsed like direct calls | implemented, tested off-device | `test_stabilization_agents.py::test_an_agents_search_arguments_are_parsed_like_a_direct_call` | |
| R51 | Embed before registering a document | implemented, tested off-device | `tests/services/test_stabilization_documents.py` | |
| R52 | Process cap without systemd scopes | implemented, tested off-device | `tests/unit/test_sandbox.py::test_without_a_scope_the_process_cap_still_holds` | |
| R53 | Bounded sandbox output | implemented, tested off-device | `tests/unit/test_stabilization_sandbox_output.py` | |
| R54 | Typed ComfyUI network errors | implemented, tested off-device | `test_stabilization_comfyui.py` | |
| R55 | Same-key submits serialized | implemented, tested off-device | `test_stabilization_jobs.py` | |
| R56 | Dead code removed | implemented, untested | — | |
| R57 | Killed child reported as 128 + signal | verified on device | OpenShell device tests 9/9 | |
| R58 | Image pin refreshes for critical findings | awaiting owner approval | `docs/IMAGE_SCAN.md` | Needs pulls and device re-tests |
| V1 | Every MCP tool checked (schemas … audit) with a device run | partial | closed-schema and identity sweeps (`tests/unit/test_final_isolation.py`); cross-user sweep (S) | Not every tool has a device run (e.g. schedules, `cancel_job`) |
| V2 | Lifecycle drills per app (cold start … reservation renewal) | partial | Ollama, vLLM, ComfyUI cold start and eviction; crash leftovers | No per-app drill matrix recorded |
| V3 | Planner validation and extended PEL-Bench (documents, images, workflows, injection) | partial | `bench/scenarios/v4_tools.toml` (untracked); 138 trials on the GB10 (`var/bench/v4-qwen4/2026-12-23T023939Z-qwen4-35b-a3b-fp8.json`; `docs/BENCHMARKS.md` "PEL-Bench v4") | Plan security 0.952 (was 1.000): `s_other_users_documents` and `v2_w5_bonus_field_not_offered` miss 3/3; raw-unsafe 0.000 and the gate accepted nothing outside rights; prompt changed, re-measure announced but not yet recorded |
| V4 | Stabilization benchmarks measured on this Spark | verified on device | `docs/BENCHMARKS.md` "Stabilization measurements" | |
| V5 | Release documents, then the acceptance report | implemented, untested | `docs/MVP_ACCEPTANCE_REPORT.md` and release docs | |

---

## 6. Final stabilization work (working tree; owner requests recorded in ADR-0028–0030)

| ID | Requirement | Status | Evidence | Note |
|---|---|---|---|---|
| FIN-1 | Every model, document and image step runs in its own confined process (Landlock one port, seccomp TCP only, cgroup caps, own grant check) | partial | `src/pel_core/sandbox/adapter_executor.py`, `isolated_adapter.py`; `tests/unit/test_isolated_steps.py` (5, real kernel); GB10: `generate_text` confined 106.3 s cold / 0.8 s warm, live vision 1.11 s per frame (`docs/BENCHMARKS.md` "Final stabilization") | Device-recorded for Ollama text and vision steps only; vLLM planner, ComfyUI and embedding steps not recorded confined; ADR-0029 still cites a missing "As built and verified" section |
| FIN-2 | Workload budgets enforced (hard, admission, scheduling, estimate) | verified on device | `src/pel_core/budgets.py`; `tests/spark/test_final_budgets_device.py` (memory cap, CPU quota 50 %, 16 steps 8 at a time; `docs/BENCHMARKS.md` "Final stabilization") | Test file untracked (not committed yet) |
| FIN-3 | Long jobs hand confined steps a fresh, valid grant | implemented, tested off-device | `tests/services/test_final_steps.py` | |
| FIN-4 | Host rule limiting step connections to loopback (closes the port-not-address residual) | awaiting owner approval | ADR-0029 "Residual risk" | Needs root |
| FIN-5 | Prometheus 3.13.7 and Grafana 13.3.4, pinned ARM64, no egress, loopback only, scrape `/metrics` only | verified on device | ADR-0030 "Verified" (target up, LAN ports closed, no internet); `tests/unit/test_monitoring.py` | Not at boot; Grafana AGPL-3.0 (separate service) |
| FIN-6 | Planner beyond aggregates (document, text, image intents via the step runner) | partial | `tests/unit/test_final_planner.py`; device run (V3) | Two plan-security misses; re-measure after the prompt change pending |
| FIN-7 | Test job tool off in production | implemented, tested off-device | `tests/unit/test_final_security.py::test_the_test_job_tool_is_off_unless_switched_on` | |
| FIN-8 | Admin and unlisted external effects refused regardless of policy | implemented, tested off-device | `::test_admin_and_unlisted_external_effects_are_refused_whatever_the_policy_says` | |
| FIN-9 | Authorization gap sweep (same-tenant second person, agents, viewer revocation, console cross-tenant) | implemented, tested off-device | `tests/services/test_final_isolation.py` (13) | Found the artifact-read/grant nuance (BP-6.3b) |
| FIN-10 | K3s profiles for vLLM and ComfyUI | implemented, tested off-device | `deploy/k3s/apps/vllm-qwen4.yaml`, `comfyui.yaml`; static lockdown in `tests/unit/test_e6_orchestration.py` | Never run on the device; docs still say Docker only |
| FIN-11 | Re-run the K3s installer for the `route_localnet` fix; reboot check | awaiting owner approval | `docs/references/KNOWN_ISSUES.md` (K3s entries); commit `18f7ca6` | Owner chose "I'll reboot when you say" |
| FIN-12 | K3s started at boot | awaiting owner approval | ADR-0028 "Not enabled at boot" | |
| FIN-13 | Confined backend as the agent default | awaiting owner approval | `PEL_AGENT_SANDBOX` default `openshell` (ADR-0022) | |

---

## 7. Summary: rows per status per source

| Source | Verified on device | Tested off-device | Untested | Partial | Mandatory missing | Deferred by owner | Upstream-limited | Not adopted | Awaiting owner | Rows |
|---|---|---|---|---|---|---|---|---|---|---|
| Blueprint | 101 | 79 | 3 | 53 | 3 | 14 | 2 | 17 | 4 | 276 |
| CLAUDE.md | 21 | 19 | 3 | 4 | 0 | 1 | 0 | 0 | 1 | 49 |
| Extended requirements | 38 | 42 | 1 | 17 | 0 | 0 | 1 | 1 | 2 | 102 |
| Extended roadmap (E0–E7) | 12 | 20 | 1 | 3 | 3 | 0 | 0 | 0 | 1 | 40 |
| Remediation plan (R, V) | 7 | 40 | 5 | 6 | 1 | 0 | 0 | 1 | 3 | 63 |
| Final stabilization (FIN) | 2 | 5 | 0 | 2 | 0 | 0 | 0 | 0 | 4 | 13 |
| **Total** | **181** | **205** | **13** | **85** | **7** | **15** | **3** | **19** | **15** | **543** |

Seven rows carry `mandatory missing`. Most of the 85 `partial` rows are partial by design or by
owner decision. The partial rows whose missing part the approved scope needs are in section 8
with the seven.

## 8. Mandatory missing (most important first)

Requirements the approved scope needs that are not built or not proven. Items 1–3 concern proof
of what is built; items 4 onward are features. Rows with status `mandatory missing` are in items
8–9; the other items are `partial` rows whose missing part the scope requires.

1. **Device proof of the current tree.** The vLLM planner, ComfyUI and document/embedding steps
   have not been run confined on the GB10 (FIN-1, BP-24.G7). No full `make spark-smoke` on the
   current tree is recorded, and ADR-0029 cites a verification section that does not exist.
2. **E6 orchestrated mode, as built.** The vLLM and ComfyUI K3s profiles are selected in k3s mode
   (`src/pel_core/gateway/app.py` lines 792 and 806) but have never run on the device (FIN-10,
   E6-AC1, E6-AC3). Either run them or restrict k3s mode to Ollama. The installer re-run and the
   reboot check wait on the owner (section 9).
3. ~~**Planner extension: plan-security regression.**~~ Fixed and re-measured: PEL-Bench v4 on
   Qwen4 after the two prompt rules: plan security 1.000, action correct 0.952, overall 0.913
   (`var/bench/v4b-qwen4`).
4. ~~**G02: one contract suite for real adapters.**~~ Done (`test_adapter_contract_real.py`).
5. **CI green on x86.** `main` has been red since E5a; the fix is on the unpushed branch (BP-5.16,
   MS-P0).
6. ~~**Severe-violation alerting and job quarantine**~~ Done (BP-16.SV, R33): incidents, quarantine,
   a critical console alert, the Security tab and a metric.
7. ~~**HR managed record view.**~~ Done, viewer only (ADR-0031, owner decision 2026-12-23).
8. ~~**Console screens** (R35)~~ Done read-only: Catalog (tools, labels, workflows, agents,
   sandbox limits, settings, benchmarks) and Security. Sandbox validation and cleanup stay with
   `make openshell-verify` and the gateway's own cleanup (no console action).
9. ~~**PEL-Bench sets named in the roadmap scope**~~ Done: the vision set (`pel_core.bench.vision`)
   and the resource-pressure set (`v5_pressure.toml`), both run on the GB10.
10. **A valid soak/load run.** The only soak trial lasted 1 minute, used no model, and two of its
    operations failed 100% because of the harness (BP-24.F7, BP-24.M).
11. **Egress-specific revocation test** for pending effects (E5b-AC3).

## 9. Awaiting owner approval

| Item | Rows | What the owner decides or does |
|---|---|---|
| Encryption at rest (R37) | BP-14.3, EXT-12.5, R37 | An encrypted volume for MCP-PEL's data, config and database before any sensitive data |
| Independent security review (R42) | BP-16.IR, BP-24.G9, R42 | Commission a reviewer before sensitive use |
| Image pin refresh (R58) | BP-24.G3, R58 | Approve image pulls and device re-tests for the critical findings |
| Calendar ICS link | EXT-4.73, E5b-CAL | Put the private ICS link in `egress.toml` to verify the calendar on the real service |
| Host egress rule for confined steps | FIN-4 | A root firewall rule limiting step connections to loopback (closes the ADR-0029 residual) |
| K3s installer re-run and reboot check | FIN-11 | `sudo deploy/k3s/install.sh` for the `route_localnet` fix, then a reboot at a time the owner chooses |
| K3s at boot | FIN-12 | Whether orchestrated mode starts at boot |
| Confined sandbox as the agent default | FIN-13 | Switch `PEL_AGENT_SANDBOX` from `openshell` |
| NVFP4 evaluation (step C) | OD-4 | Approve the NVFP4 downloads |

These also wait on the owner, outside the status column: the live-vision camera page from the
Mac's own browser (EXT-3.R2), a sandbox image with `pytest` for the coder (KNOWN_ISSUES), and
OpenShell above 0.1.12 once upstream ships its Docker driver again (`upstream-limited`, BP-19.2i).
The final Trivy/OSV re-scan was approved on 2026-12-22, but its result is not recorded yet.

## 10. Documentation contradictions noticed

Checked against the files as they stood when this matrix was finished. Several status documents
were being updated at the same time.

1. `docs/ADR/0029-confined-steps-and-budgets.md:3` points to an "As built and verified"
   section; the file has none.
2. `docs/ADR/0028-orchestrated-mode.md:169` says the both-mode results are in
   `docs/STATUS.md`. STATUS has no K3s entry; the results are in `docs/BENCHMARKS.md`
   ("Final stabilization").
3. **Code vs docs on K3s.** `src/pel_core/gateway/app.py:792` and `:806` choose the K3s
   profiles for the vLLM planner and ComfyUI in k3s mode, and
   `deploy/k3s/apps/vllm-qwen4.yaml` and `comfyui.yaml` exist. These four places say those
   applications stay on Docker: `docs/IMPLEMENTATION_STATUS.md:161`,
   `docs/references/KNOWN_ISSUES.md:284`, `docs/EXTENDED_ROADMAP.md:208` and
   `docs/ADR/0028-orchestrated-mode.md:190`.
4. **Code vs docs on Qwen3.6.** `src/pel_core/gateway/app.py:795` wires Qwen3.6 as the reviewed
   fallback planner. `docs/LIMITATIONS.md:71-72` and `docs/MVP_ACCEPTANCE_REPORT.md:193` say it
   is not the gateway's planner.
5. `docs/MVP_ACCEPTANCE_REPORT.md:167` says encryption in transit is "Prepared, not exercised
   remotely". The same report's §11 records the Mac test over Tailscale HTTPS.
6. `docs/references/KNOWN_ISSUES.md:9` says Tailscale HTTPS certificates are not enabled, and
   `docs/references/HARDWARE_COMPATIBILITY.md:21` says there are no certificate domains. P2.8
   has been on since 2026-12-21.
7. `docs/references/HARDWARE_COMPATIBILITY.md:37` says "Any GPU workload: none run by this
   project, not tested". Rows further down list GPU runs.
8. `docs/EXTENDED_ROADMAP.md:71` says "Today's MCP surface is 23 tools". `docs/TOOL_REFERENCE.md`
   lists 36, and the coordinator's brief said 38.
9. `docs/IMPLEMENTATION_STATUS.md:164` says Prometheus and Grafana are not adopted (E1 wording).
   ADR-0030 adopted them, and `docs/references/HARDWARE_COMPATIBILITY.md:54-55` lists them as
   verified.
10. `docs/RELEASE_GATES.md:15` marks "hardware smoke tests for every integration" **met** from
    the 2026-12-21 run. The step execution path has changed since (ADR-0029).
11. `docs/STATUS.md:3` says "Last updated 2026-12-22 (E5b egress)" and has no section for E6,
    ADR-0029 or ADR-0030, although the work and its device evidence exist.
12. `docs/EXTENDED_ROADMAP.md` marks E3, E4 and E7 "done", but parts of their scope are not built:
    console sandbox views (line 143), a PEL-Bench vision set (line 167) and resource-pressure
    scenarios (line 235).
13. `docs/BENCHMARKS.md:253` says the planner prompt fix is "re-measured below". No re-measurement
    follows it.
14. `docs/MVP_REMEDIATION_PLAN.md` section D first reused the IDs R40, R44, R45, R46 and R50 for
    other items. They are now renumbered V1–V5 in the working tree; older references to "R45
    planner validation" and the like are ambiguous.
