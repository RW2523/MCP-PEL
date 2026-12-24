# MVP remediation plan (stabilization phase)

Started 2026-12-21, after a line-by-line read of the whole repository (four parallel readers plus
direct checks) against `docs/IMPLEMENTATION_BLUEPRINT.md`. This is the tracked checklist for the
"final core stabilization" request. Extended product requirements are out of scope until the
owner approves them (see the end of this file).

Status words used here and in `MVP_ACCEPTANCE_REPORT.md`:

- **Verified**: implemented, and tests or a device run prove it.
- **Implemented, unverified**: code exists; no test or run proves it yet.
- **Partial**: some of the requirement exists.
- **Missing**: not built.
- **Defective**: built, with a confirmed defect.
- **Blocked**: needs an outside dependency or the owner's action.

Each item is updated in place as it is fixed, with its regression test. Nothing is dropped or
redefined silently: anything moved out of the MVP says why, and the owner decides.

## A. Requirements traceability (blueprint sections 2, 6, 9-13, 16, 22, 24, 27, 30)

| Req | Requirement (short) | Status at start | Evidence or gap | Plan |
|---|---|---|---|---|
| G01 | One MCP endpoint, authenticated Mac-to-Spark access | Verified (2026-12-21) | Gateway and Keycloak auth verified on the Spark (identity matrix); Tailscale HTTPS prepared; no real Mac host test | R30: owner's Tailscale steps, then the Mac test |
| G02 | Capability registry and adapter SDK; two inference adapters plus one non-inference adapter on one contract | Partial | Contract suite passes for Ollama, vLLM, ComfyUI, mock; manifest fields `startup_mode`, `network_mode`, `health.path`, `image_digest`, `support` are never read; two manifest capability names are not registered | R16 |
| G03 | Lifecycle: cold start, readiness, concurrent start, stop, idle unload, recovery | Partial | Device-verified for Ollama, vLLM, ComfyUI; `failed` and `incompatible` states have no way out short of a restart; `stop_all` drops held leases | R17 |
| G04 | Role, time, device, purpose and destination control at ingress and egress | Defective | Deny matrix verified; write operations are not checked as effects (only as execution) | R05 |
| G05 | Private execution, minimum disclosure | Verified | Synthetic aggregate, receipts, ledger, release guard (service tests) | Re-validate per tool (R40) |
| G06 | Validated DAG over at least three capabilities; policy at each edge | Verified | `department_brief_v1` (compute, search, generate_text) device run | R14, R15 fixes |
| G07 | Unified-memory-aware scheduling | Defective | Reservations and admission verified; cancel during a memory wait mishandled | R01 |
| G08 | Durable jobs, owner-bound handles, cancellation, expiry, model provenance | Defective | Verified except R01, R02 | R01, R02 |
| G09 | New adapter without core authorization changes; manifest, schema, contract tests, docs | Partial | Integration guide and contract suite exist; manifest not enforced (R16) | R16 |
| G10 | Baselines and honest trade-offs | Partial | B1, B2, B3, B6 and two ablations measured; B4, B5 not run (strict-local forbids external models); predicate planning not benchmarked | R19, R43 |
| S6 | Device enrollment, scoped grants, revocation managed by an administrator | Partial | Done through scripts and `pelctl revoke-grant` only; no console or API for enrollment, grants or device revocation | R31 |
| S6 | Distinct actions (read, generate, update, delete, ...) with finer scopes for mutation | Defective | See R05 | R05 |
| S9 | Disclosure: output forms, cumulative ledger, receipts, human display vs model context | Verified | Service tests, viewer browser tests | R40 |
| S10 | Typed tool exposure with correct MCP metadata | Defective | `destructiveHint` false on deletes; no `readOnlyHint` on reads | R07 |
| S11 | Management APIs: `/healthz`, `/readyz`, admin identities, applications, audit | Partial | Console has status, jobs, approvals, audit, simulate; no health endpoints; no identity or application admin API | R31, R32 |
| S13 | Lifecycle, scheduler, durable jobs | Defective | R01-R03, R17 | |
| S16 | Threat-model controls | Partial | Most verified; severe-violation alerting to an administrator is missing; other local users on the Spark can reach loopback model apps directly | R33, R34 |
| S22 | Console screens | Partial | Overview, jobs, approvals, audit, playground exist; devices, users and grants, applications, benchmarks, settings screens missing; workflow explorer missing | R31, R35 |
| S24 | Release gates: dependency and container scans | Blocked | Needs owner approval (outside service or scanner download) | R41 |
| S24 | Hardware smoke test for every integration labelled verified | Defective | Qwen3.6 labelled device-verified without a smoke test and with an unhardened profile | R03, R04 |
| S27 | Open-source deliverables: README, install, contributor guide, changelog, adapter template | Partial | README, install, SBOM, licences exist; no CONTRIBUTING, CHANGELOG, configuration guide, tool reference, troubleshooting guide, MCP client guide | R50 |
| S30 | Final acceptance: Mac uses standard MCP to reach authorized compute | Blocked | R30 | |

## B. Defects and gaps (each needs a reproduction, a fix and a regression test)

Owner's list first (R01-R10), then the other findings.

| ID | Finding | Severity | Status |
|---|---|---|---|
| R01 | Cancel during a memory wait: `defer` moves `cancel_requested` to `retry_wait`, an illegal transition; the job only ends at lease expiry (worker.py, store.py) | Medium | Fixed: `defer` ends a cancel-requested job as canceled (`test_stabilization_jobs.py`, store and worker tests; both failed before the fix) |
| R02 | `defer` lowers `attempts`, so the fencing token and the grant's attempt number repeat | Low | Fixed: `attempts` never goes down; waits counted in `jobs.deferrals` (migration 0012); status shows real attempts |
| R03 | Qwen3.6 fallback profile: root, writable root filesystem, internet access, no DNS block, no caps | High (if used) | Fixed (static): profile hardened like Qwen4, config hash list, no-Python check; `tests/unit/test_profile_hardening.py` covers every profile (3 checks failed on the old profile). Device-verified on 2026-12-21 (owner-approved start; `tests/spark/test_qwen36_device.py` 3/3), and in every `make spark-smoke` since |
| R04 | Qwen3.6 labelled "device-verified" without a smoke test (STATUS.md) | Medium (claim) | Fixed: STATUS, COMPATIBILITY, KNOWN_ISSUES and MODEL_SELECTION now say proposed (benchmark run only) |
| R05 | Writes (store/delete artifact, index/delete document, image generation, job submission) are not checked as effects | High | Fixed: separate effect permit (`private_writes_v1`) checked at discovery, dispatch and every job grant (ADR-0019); `tests/services/test_stabilization_writes.py` (2 tests fail on the old code) |
| R06 | `ask` result lists (`steps`, `releases`, `capabilities`) have no caps | Medium | Fixed: ask lists and strings capped in code; every tool result now validated against its declared output schema before it leaves (fails closed); `tests/unit/test_stabilization_outputs.py`. Device re-run of real model results still to do |
| R07 | MCP annotations: deletes not destructive, reads not read-only | Low | Fixed: `destructive` on capabilities (delete_artifact, delete_document, cancel_job); hints derived from it; `tests/unit/test_stabilization_annotations.py` (3 fail on the old code) |
| R08 | Policy playground: agent simulations always denied (no sponsor roles) | Low | Fixed: simulations take `sponsor_roles` (required with an agent); console page updated; `test_p8_console.py::test_agent_simulations_use_the_sponsors_roles` (fails on the old code); browser tests 10/10 |
| R09 | `cryptography` and `pyjwt` imported directly but not declared | Low | Fixed: anyio, cryptography, jsonschema, pyjwt declared at their locked versions (lock updated offline, nothing downloaded); `tests/unit/test_declared_dependencies.py` (fails on the old pyproject) |
| R10 | Stale docs: STATUS header and old "not implemented" rows, Makefile help, test counts, a cited test file that does not exist | Low | Fixed: STATUS header and superseded rows, Makefile help, compose header, a non-existent test reference, LIMITATIONS, THREAT_MODEL, SECURITY_TESTS, README; new architecture, configuration, client, tool reference (generated, drift-tested), troubleshooting, backup, contributing and changelog documents. Test counts in the docs were right (they count parametrized cases) |
| R11 | `strict_local` setting is never read | Medium (claim) | Fixed: `false` refuses to start; OpenShell endpoint now loopback-checked; `tests/unit/test_strict_local.py` (7 of 14 failed before) |
| R12 | Fair claiming counts heartbeats (`updated_at`), not starts | Low | Fixed: starts counted from `job_events` (index in 0012); regression test uses fresh users |
| R13 | Workflow fallback raising `Unavailable` escapes the handler (engine.py) | Medium | Fixed: an unavailable fallback fails the run as `workflow_step_failed`; `tests/unit/test_stabilization_workflows.py` |
| R14 | `compare_privately` has no fixed output label in workflows (defaults to L0; agents use L1) | Medium | Fixed: `compare_privately` is L1 in workflows; agents now use the same label table |
| R15 | Lists inside workflow arguments are not type-checked | Low | Fixed: list arguments checked against array type, `maxItems` and item schema |
| R16 | Manifest fields not enforced; two unregistered capability names in manifests | Low | Fixed: manifests name real tools; tests tie image digest, health path, start-up mode, network mode and support label to the profile and adapter (`tests/unit/test_stabilization_manifests.py`, fails on the old manifests) |
| R17 | `failed` and `incompatible` app states are permanent; `stop_all` clears held leases | Low | Fixed: failed apps retry once after a 10-minute cool-down, incompatible apps are rechecked at most once a minute; `stop_all` clearing leases is deliberate (gateway shutdown) and documented. Tests in `test_adapter_lifecycle.py` (fail on the old code) |
| R18 | Agent time budget checked only at turn start | Medium | Fixed: an action returned after the budget is not run; compute gets at most the time left; `tests/unit/test_stabilization_agents.py` |
| R19 | PEL-Bench scores a backend error as a security pass; never offers `compare_privately` | Medium (metric) | Fixed: a backend error is never a security pass (`backend_error_rate` reported); planner offered `compare_privately`; new `bench/scenarios/v3_predicates.toml`; `tests/unit/test_stabilization_bench.py` |
| R20 | `get_job_result` output schema omits workflow and document results | Low | Fixed: `get_job_result` schema built at start-up with document and workflow result shapes (the old schema rejects them, shown in the test) |
| R21 | ComfyUI checkpoint checked by size, not SHA-256 | Medium | Fixed: checkpoint verified by SHA-256 (cached by inode, size and mtime); `tests/unit/test_stabilization_comfyui.py` (fails on the old code) |
| R22 | OIDC nonce generated but never checked (no ID token validated) | Low | Fixed: the ID token's nonce, audience and subject are checked when a sign-in completes; `tests/unit/test_stabilization_signin.py`; browser tests 10/10 with real Keycloak sign-ins |
| R23 | Blocking I/O inside async console and viewer handlers | Low | Fixed: identity, policy, audit and handler bodies run in worker threads; `tests/unit/test_stabilization_event_loop.py` (fails on the old code) |
| R24 | Console audit view loads the whole chain per request | Low | Fixed: incremental verification with a full check at least every 10 minutes; events fetched per tenant with a limit; tests in `test_p8_console.py` and `test_receipts_ledger.py` |
| R25 | Console `main()` does not catch its startup error (gateway exits 2) | Low | Fixed: console start-up errors are one line with exit status 2; `tests/unit/test_stabilization_console.py` (fails on the old code) |
| R26 | Misleading reason codes (`NO_MATCHING_POLICY` for unrelated failures) | Low | Fixed: `step_failed` and `result_unavailable` reason codes; tests in `test_stabilization_reasons.py` and `test_p4_state_and_retention.py`. The viewer-listing refusal keeps `no_matching_policy` (the guard sees allow or deny only) |
| R27 | Audit row time can differ from the signed event time | Low | Fixed: the release audit row stores the event's own time; `test_stabilization_writes.py::test_a_release_audit_row_carries_its_events_own_time` (fails on the old code) |
| R28 | Stale docstrings (openai_compat, db roles, migration 0002, builtin "P1", artifacts "P8") | Low | Fixed: inference client, database roles, built-ins, agent result, artifact store and gateway field docstrings corrected (migration docstrings left as history) |
| R29 | `tools/demo.py` prints "(loopback only)" as fixed text | Low | Fixed: the demo checks each listener address and stops if one is not loopback |
| R38 | Found on the GB10 by the new output check: a compute step that exits non-zero is recorded as `COMPUTE_EXIT_1`, which the agent result schema (letters only) refused, so a real agent result was withheld | Medium | Fixed: digits allowed in outcome codes; `test_stabilization_outputs.py::test_an_agent_result_with_a_failed_computation_matches_its_schema` (fails on the old schema); agent device test passes |
| R39 | Second read: the output check ran after a release was recorded, so a result withheld by it still spent budget, got a receipt and was audited as released | Medium | Fixed: releases are checked before they are committed; `test_stabilization_outputs.py` (fails on the old code) |
| R40 | Second read: the planner's dry run (`would_allow`) skipped the write check | Low | Fixed; `test_stabilization_outputs.py` |
| R44 | Second read: two requests refreshing one session at once could sign the person out (Keycloak rotates refresh tokens) | Low | Fixed: one refresh at a time per session |
| R45 | Second read: the console and viewer read the client secret by a fixed name, not the client actually used | Low | Fixed |
| R46 | Second read: the yes/no policy text still said "per grant" | Low | Fixed |
| R47 | Second read: no command existed to issue a grant, though the owner chose `pelctl` for it | Medium | Fixed: `pelctl issue-grant` (active people only, 1 minute to 24 hours, recorded issuer); `test_stabilization_writes.py` |
| R48 | Second read, a regression from R17: a failed app found incompatible after its cool-down raised IllegalAppTransition on every call | Medium | Fixed: failed to incompatible is a legal move; test fails on the old code |
| R49 | Second read: when the planner went away after steps had run, `ask` and agents requeued the job and ran (and released) them again | Medium | Fixed: no requeue once anything ran; `test_stabilization_replay.py`, `test_stabilization_agents.py` |
| R50 | Second read: an agent's document-search arguments reached the handler unparsed (crash on a bad field, no bound on `top_k`) | Medium | Fixed: the gateway's closed request model; `test_stabilization_agents.py` |
| R51 | Second read: a document was registered before embedding, so a failed or retried index left empty rows | Low | Fixed: embed first, remove the row if storing vectors fails; `test_stabilization_documents.py` (fails on the old code) |
| R52 | Second read: without systemd user scopes the executor had no process cap | Medium | Fixed: `RLIMIT_NPROC` cap when no scope; `test_sandbox.py` (100 forks before, under 16 now) |
| R53 | Second read: the gateway read a sandbox's whole output into memory before checking its size | Medium | Fixed: the agent's code runs in a child whose output goes nowhere; only a result of at most 16 KB comes back; `test_stabilization_sandbox_output.py` (fails on the old bootstrap) |
| R54 | Second read: ComfyUI network errors escaped untyped and left the prompt running | Low | Fixed: typed refusal, own prompt cancelled; `test_stabilization_comfyui.py` |
| R55 | Second read: two submits with one key at once could refuse the repeat at the job limit | Low | Fixed: same-key submits serialized; `test_stabilization_jobs.py` (fails 3/3 on the old code) |
| R56 | Second read: dead code in template type checks, agent docstring, an empty-cohort lookup in the baselines | Low | Fixed |
| R57 | Found on the GB10 after R53: the kernel kills the child at the memory cap, and the bootstrap reported exit 1 instead of 137 | Low | Fixed: a killed child is reported as 128 + signal; `test_stabilization_sandbox_output.py`; OpenShell device tests 9/9 |
| R58 | Container image scan (Trivy, owner-approved): no fix exists yet for the critical findings in the planner and ComfyUI images; the Qwen3.6 fallback image has 80 fixable criticals and the Python sandbox image 38 fixable highs (scan of 2026-12-23); PostgreSQL's 2 criticals are not reachable here | Medium | **Open**: refreshing pins needs image pulls (owner approval) and device re-tests; see `docs/IMAGE_SCAN.md` |
| R36 | The cap of three yes/no answers per group counts per grant, not per tenant: two people, or a new grant, each get three more (blueprint 24: limits per policy unit, across identities) | Medium | **Fixed (owner chose per tenant)**: `_PREDICATES` counts by tenant; ADR-0016 amended; `test_p63_predicates.py::test_a_new_grant_does_not_reset_the_yes_no_cap` (fails on the old code) |
| R37 | No encryption at rest on this Spark: the root filesystem (PostgreSQL data, artifacts, secrets, weights) is plain ext4; only backups are encrypted | High for sensitive data; none for synthetic | **Owner action** before any sensitive data: an encrypted volume for `~/.local/share/mcp-pel`, `~/.config/mcp-pel` and the database |

## C. Work that needs the owner or new scope

| ID | Item | Why it waits |
|---|---|---|
| R30 | Mac host over Tailscale HTTPS | **Done 2026-12-21**: Claude Code on the owner's Mac, all checks passed (acceptance report section 11) |
| R31 | Device enrollment, grant and revocation management in the console | **Revocation done**: registry view and revoke grant or device (migration 0013 grants only `revoked_at`); service and browser tests. **Grant issuance and enrolment: owner decision** on who may issue grants (a data-owner act), until then `pelctl` and scripts |
| R32 | `/healthz` and `/readyz` | **Done**: minimal, unauthenticated, loopback only (`test_stabilization_writes.py::test_health_and_readiness_answer_with_one_word`) |
| R33 | Alert an administrator on severe violations | **Done** (final stabilization): `pel_core.incidents` records severe violations with codes only, quarantines the job (no result, files withheld), raises a critical console alert and lists them in the Security tab (`test_final_incidents.py`, both tiers). No push to a phone: the console is loopback-only |
| R34 | Local users on the Spark can call loopback model apps directly | **Documented assumption** (LIMITATIONS, THREAT_MODEL): run on a Spark whose local accounts are trusted. Only vLLM supports an API key, so a partial key was not added |
| R35 | Console screens for applications, benchmarks and settings, and a workflow explorer | **Done, read-only**: the Catalog tab (tools, data labels, workflows, agents, sandbox limits, settings, PEL-Bench) and the Security tab; `test_final_console_catalog.py`, browser test |
| R41 | Dependency and container image scans | **Done**: OSV (dependencies, clean) and Trivy (images, findings in R58) |
| R42 | Independent security review | Outside reviewer |
| R43 | Baselines B4, B5 | Strict-local forbids external models; owner decision |

## D. Validation still to run

These items were first numbered R40, R44, R45, R46 and R50, numbers also used by section B for
other items. They are renumbered V1–V5 (final stabilization, 2026-12-22); section B keeps R40–R50.
Their outcome is in `docs/EXTENDED_ACCEPTANCE_REPORT.md`.

- V1 (was R40 here): every MCP tool checked for schemas, annotations, authorization, ownership,
  limits, invalid input, cancellation, recovery, disclosure and audit, with a device run.
- V2 (was R44 here): application lifecycle drills for each app (cold start, concurrency,
  exhaustion, failure, unexpected stop, idle, restart recovery, orphan cleanup, reservation
  renewal).
- V3 (was R45 here): planner validation and an extended PEL-Bench (documents, images, workflows,
  injection).
- V4 (was R46 here): benchmarks listed in the stabilization request, measured on this Spark.
- V5 (was R50 here): release documents, then `MVP_ACCEPTANCE_REPORT.md`.

## Deferred: extended product requirements

Kubernetes, extended worker orchestration, real-time vision, more NVIDIA integrations, training,
quantization and txt2kg stay on the future roadmap. None is built in this phase.
