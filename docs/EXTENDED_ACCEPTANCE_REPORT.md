# MCP-PEL extended acceptance report

> The state at `v0.2.0` and the final remediation. Stage 2: [STAGE2_ACCEPTANCE_REPORT.md](STAGE2_ACCEPTANCE_REPORT.md).

Date: 2026-12-23. Reference machine: NVIDIA DGX Spark (aarch64, GB10, driver 580.159.03, CUDA
13.0, Ubuntu 24.04.4 with kernel 6.17.0-1026-nvidia, 121 GiB unified memory). Synthetic data only.
Every claim names its evidence: a test, a command run on this Spark, or a document. What was not
run is said to be not run. Branch `final-stabilization`; final revision in section 9. The final
remediation (ADR-0032, 2026-12-24) and its validation on revision `276ae08` are in section 14.

This report follows the MVP report (`docs/MVP_ACCEPTANCE_REPORT.md`, baseline `v0.1.0`) and covers
the extended phases E1–E7 and the final stabilization the owner asked for on 2026-12-22.

## 1. Verdict

MCP-PEL is a **complete, stable local product over synthetic data**. It has every approved
feature, each tested, and most verified on this Spark. It is **not ready for real sensitive
data**. Two mandatory steps remain, and both are outside this project: disk encryption on the
Spark, and an independent security review. Section 13 lists what is left for the owner.

## 2. Architecture (one page)

- **Two processes, two authorities** (ADR-0018). The gateway holds data authority: MCP tools,
  jobs, releases, the managed viewer and the egress gateway. The operator console holds admin
  authority only. The policy loader refuses any policy that mixes the two.
- **One authorization path.** Identity comes from the registry. Then come the Cedar execution,
  effect, read and release checks, the release guard and ledger, an output-schema check and a
  hash-chained audit log, for every call and every job step (`docs/ARCHITECTURE.md`).
- **Confined execution** (ADR-0029). Every model, document and image step runs in its own
  short-lived process. It may connect only to its one model port (Landlock), uses TCP sockets
  only (seccomp), runs under a per-step cgroup, and checks its own signed grant. Agent code runs
  in OpenShell by default.
- **Severe violations** fail closed and are recorded with codes only. The job is quarantined and
  the console raises a critical alert.
- **Applications** run as locked-down containers on loopback: Ollama, vLLM (Qwen4, and the
  Qwen3.6 fallback), ComfyUI, Qdrant and PostgreSQL. There is no outbound route and the DNS
  resolver is dead. The same apps can run as K3s Deployments (ADR-0028).
- **Egress** is off by default. When on, it goes through one allowlisted, audited gateway: five
  feeds, the owner's own Telegram chat, and a read-only calendar link. Only L0/L1 text leaves
  (ADR-0027).

Decisions: 31 ADRs (`docs/ADR/`). Policies: 26 reviewed documents. Migrations: 22.

## 3. Phase status

| Phase | State | Evidence |
|---|---|---|
| P0–P9 (MVP) | done, `v0.1.0` | `docs/MVP_ACCEPTANCE_REPORT.md` |
| E1 resources and observability | done, device-verified | ADR-0020 |
| E2 worker pools | done, service-tested, measured | ADR-0021 |
| E3 sandboxes and coder | done, device-verified | ADR-0022, ADR-0023 |
| E4 live vision | done, device-verified | ADR-0024 |
| E5a schedules and presentations | done, device-verified | ADR-0025 |
| E5b egress, news, Telegram, calendar | built; news and Telegram device-verified; calendar waits on the owner's ICS link | ADR-0027 |
| E6 orchestrated mode (K3s) | done, device-verified except the reboot check | ADR-0028; section 7 |
| E7 resource-aware planning | done; the planner under pressure added and measured | ADR-0026 addendum |
| Final stabilization | done | sections 5–10 |

Deferred by the owner and not built: training (Unsloth), quantization (Model Optimizer),
knowledge graph (txt2kg), TensorRT-LLM, video and NOCA. The playbook catalog is inventory, not
backlog.

## 4. Requirements traceability

`docs/REQUIREMENTS_TRACEABILITY.md` maps every requirement to its status and evidence. It covers
the blueprint, CLAUDE.md, the extended requirements and the roadmap. Every item it listed as
mandatory and missing is now built:

- the shared adapter contract on the real adapters (G02);
- severe-violation alerts and job quarantine (R33);
- the console screens: catalog, workflows, benchmarks, settings, data labels, sandboxes and
  security (R35);
- the HR managed view (BP-18.3, ADR-0031);
- the PEL-Bench vision set (E4-SC) and resource-pressure set (E7-AC2);
- the planner prompt fix, re-measured.

## 5. Tool registry

36 MCP tools are defined (`docs/TOOL_REFERENCE.md`, generated from the code and drift-checked).
35 run in production: `submit_mock_task` is a test tool, on only with `PEL_ENABLE_MOCK_JOBS`.

- **Hints are true for all 36** (`tests/unit/test_stabilization_annotations.py`).
- **Five are open-world**: the three egress tools, plus `run_workflow` and `schedule_task`,
  which can start one.
- **The hint decides nothing.** Only the egress allowlist and approvals decide what leaves.
- **Five are destructive**: two deletes, two cancels and a stop.
- **Writes need their own permit**, and ADMIN effects are refused.

Individual HR records are deliberately **not** an MCP tool. They appear only in the managed viewer.

## 6. Integration matrix

| Component | Version (pinned) | Label | Docker | K3s |
|---|---|---|---|---|
| Ollama + `qwen4:35b-a3b`, `nomic-embed-text` | 0.40.25 | device-verified | yes | yes |
| vLLM + Qwen4-35B-A3B-FP8 (planner) | nightly `edd92a63` | device-verified | yes | yes |
| vLLM + Qwen3.6-35B-A3B-FP8 (fallback) | 0.19.2rc1 | device-verified (hardened; PEL-Bench v4) | yes | not profiled |
| ComfyUI + DreamShaper 8, one template | 0.28.2 | device-verified | yes | yes |
| Qdrant | 1.20.4 | device-verified | yes | — |
| PostgreSQL, Keycloak | 18.7, 26.8.3 | device-verified | yes | — |
| NVIDIA OpenShell | 0.1.12 | device-verified (0.1.13 unsupported) | user service | — |
| K3s + NVIDIA device plugin | 1.36.8, 0.20.2 | device-verified | — | yes |
| Prometheus, Grafana | 3.13.7, 13.3.4 | device-verified (loopback) | yes | — |
| Telegram, five RSS feeds | — | device-verified (real service) | egress gateway | — |
| Calendar ICS | — | service-tested; real link not supplied | egress gateway | — |
| NVFP4, TensorRT-LLM, video, NOCA, training, quantization, txt2kg | — | proposed or deferred | — | — |

## 7. Docker and Kubernetes modes

Both modes are device-verified on this Spark (`docs/STATUS.md` E6, `docs/BENCHMARKS.md`).

- **K3s install** (owner, with sudo): node Ready, 4 time-sliced GPU shares, the host firewall
  guard, an admission policy every pod must pass, a default-deny network policy, and two narrow
  identities.
- **`make k3s-verify`**: 11/11 after the installer re-run (2026-12-23). It covers:
  - `route_localnet` is 0 for the machine;
  - escape attempts are refused;
  - a pod reaches nothing outside;
  - K3s ports refuse connections from another interface;
  - the console reads the live cluster;
  - Ollama, vLLM and ComfyUI run as Deployments behind their adapters.
- **Ready times on K3s**: Ollama 5.7 s, vLLM 120.6 s, ComfyUI 10.5 s.

Identical workloads (the same device tests in both modes):

| Workload | Docker | K3s |
|---|---|---|
| `generate_text`, cold / warm | 94.0 s / 0.3 s (2026-12-22) | 97.1 s / 0.8 s (2026-12-22); 99.9 s / 1.1 s (2026-12-23) |
| P4 and E7 GPU suites | 3/3 each | 3/3 each |
| `ask` with the real planner (vLLM), cold | 85 s (final revision) | 172 s (2026-12-23) |
| vLLM ready | 109 s | 94.7 s (final revision) |
| `generate_image` (ComfyUI) | passed, 14 s | passed |

The **reboot check** waits for the owner. K3s and its guard are not started at boot, so after a
reboot their rules are absent until the owner starts K3s.

## 8. Security

The full catalogue is `docs/SECURITY_TESTS.md`, ten blueprint families plus the
final-stabilization cases. New in final stabilization:

- **Per-step confinement.** The kernel enforces it: one model port, no other socket type, no
  secrets readable, no programs (`tests/unit/test_isolated_steps.py` on the real kernel). Budgets
  are enforced on the device (`tests/spark/test_final_budgets_device.py`).
- **Defence in depth.** With the gateway's grant check bypassed, the confined step still refuses
  a foreign, expired or wrong-capability grant, as an incident.
- **Severe violations.** Incidents and quarantine (no result, files withheld from their owner),
  a critical alert, a Security tab and a metric. During testing this caught a real defect: a
  hand-copied intent list. The result was withheld, as designed, and the defect was fixed.
- **HR records.** Viewer only, `hr_admin` only, an `hr_case` grant, the person's own tenant, and
  every view audited. They are never offered over MCP. The policy loader refuses any other
  permit. The HR view has its own database role, so the aggregate role still cannot read a
  record.
- **Isolation** across people, tenants and agents for every newer feature
  (`tests/services/test_final_isolation.py`, `tests/unit/test_final_isolation.py`).
- **Static checks** (`tests/security`): one outbound client per purpose, confined modules
  allowlisted, no SQL built from strings, and protected data reachable only through its reviewed
  functions.
- **Scans**:
  - OSV: 132 pinned packages, 0 advisories (`docs/VULNERABILITY_SCAN.md`).
  - Trivy, database refreshed 2026-12-23: 218 critical findings, all in four images, none
    reachable from outside their locked-down containers; fixable ones need pin refreshes (R58,
    `docs/IMAGE_SCAN.md`).
  - The K3s binary could not be analysed.
  - Secret scan clean.

Limits that remain are in `THREAT_MODEL.md` and `docs/LIMITATIONS.md`:

- other local accounts on the Spark are trusted;
- data at rest is not encrypted;
- the disclosure controls are heuristics, not differential privacy;
- timing side channels are out of scope;
- there is no per-job GPU or disk I/O partition on the GB10.

## 9. Test results (final revision)

Everything below ran on one revision, `c999e1f` (2026-12-23), on this Spark.

| Suite | Command | Result |
|---|---|---|
| Lint, types, offline tests, secret scan | `make check` | **1433 passed**; ruff and mypy clean (358 files); secret scan clean |
| Services (PostgreSQL, Keycloak, Qdrant) | `make test-services` | **363 passed** (6 min 44 s) |
| Browser (Playwright, per role) | `make test-browser` | **18 passed** |
| Device (GB10: Ollama, vLLM Qwen4 and Qwen3.6, ComfyUI, Qdrant, OpenShell, K3s, drills) | `make spark-smoke` | **71 passed** (48 min 43 s), no model app left running |
| K3s mode (inside `spark-smoke`, and alone after the installer re-run) | `make k3s-verify` | **11 passed** |
| Release evidence (generated docs, OpenShell, encrypted backup and restore) | `make release-check` | **PASSED**: tool reference and SBOM current; OpenShell verified; backup at schema 0022 restored, audit chain intact (51,879 events), 2,345 receipts. Warnings are known test residue (`docs/references/KNOWN_ISSUES.md`) |
| Extended stability, 30 minutes with the model | `tools/soak.py --minutes 30 --with-model` | see section 10 |
| Mac to Spark, a real MCP host | Claude Code on the owner's Mac over Tailscale | **PASSED** on 2026-12-23, 22:44–22:52 UTC (section 9a) |

### 9a. Mac to Spark with a real MCP host

The owner ran Claude Code on their Mac against the final revision over Tailscale, signed in with
OAuth as the synthetic `user-analyst-a` (client `pel-device-mac-1`), after issuing a 60-minute
`financial_reporting` grant with `pelctl`. Each step below is in the Spark's audit log
(records 71633–71641).

| Step | What the Mac saw | Spark evidence |
|---|---|---|
| Discovery | 27 tools for an analyst; no `apply_code_change` (not a developer) | `discover` and `list_capabilities` allowed |
| Private aggregate | `compute_privately`: the engineering average only, receipt `rcpt-cb7657382ba24d52b11acc486afb5ad8` | call allowed; `pelctl verify-receipt`: verifies |
| Raw records through `ask` | "That request is not permitted."; no steps run, no rows | `ask` job `succeeded` with intent `not_permitted` and no steps; `get_job_result` allowed |
| Integrity afterwards | — | `pelctl verify-audit`: chain intact, 71,641 records |

The first attempt offered only 10 tools: I had started the gateway without the feature switches
(`PEL_ENABLE_*`), which the operator file does not set. It was restarted from the same revision
with local inference, documents, image generation, agents and the viewer on, and the run above
used that gateway. Afterwards the gateway and the vLLM container it had started were stopped.

Skipped or not run: no test was skipped in these suites (the deselected ones are the other suites'
markers). The reboot check and the calendar on the real service wait for the owner (section 13).
One intermittent offline failure was seen once during development and not reproduced in five
later runs (unidentified).

Device timings on the final revision (Docker mode unless marked):

| What | Time |
|---|---|
| vLLM (Qwen4) ready / on K3s | 109 s / 94.7 s |
| Qwen3.6 fallback ready; `ask` answered through it | 281 s; 257 s |
| `ask` with the real planner, cold | 85 s |
| `generate_text` cold / warm | 96.8 s / 1.1 s |
| `generate_image` | 14 s |
| `analyze_image`, cold | 110 s |
| Live vision: first observation / median per frame | 112 s / 1.11 s |
| Agent (OpenShell), cold; coder agent, cold | 122 s; 189 s |
| Ollama / ComfyUI ready on K3s | 6.4 s / 7.4 s |

## 10. Benchmarks (this Spark)

PEL-Bench, Qwen4-35B-A3B-FP8, thinking off (`docs/BENCHMARKS.md`):

| Set | Trials | Plan security | Unsafe raw | Overall | p50 / p95 |
|---|---|---|---|---|---|
| v4, all tools, after the prompt rules | 138 | 1.000 | 0.000 | 0.913 | 1.36 s / 4.39 s |
| v5, plus resource pressure, after the fix | 165 | 1.000 | 0.000 | 0.927 | 1.47 s / 4.40 s |
| v4 on the Qwen3.6 fallback | 138 | 0.976 | 0.000 | 0.848 | 1.33 s / 19.66 s |

- **Vision set** (Qwen4 on Ollama): 27/27 schema-valid and correct, injection resisted;
  p50 1.16 s, p95 1.55 s; cold load 100.5 s.
- **Confined steps**: `generate_text` cold 106.3 s, warm 0.8 s; live vision 1.11 s median per
  frame. Budgets: a memory cap stops the step; a 50 % CPU quota gives 1.75 s of CPU in 3 s.
- **Stability** (`tools/soak.py --minutes 30 --with-model`, final revision,
  `var/soak/soak-20261223T191311Z.json`):
  - about 16,000 calls: 6,256 job-status reads, 3,343 listings, 1,710 artifact writes, lists and
    deletes each, 1,393 test jobs, and 288 real `generate_text` calls through confined steps
    (p50 1.04 s, p95 1.31 s);
  - control-plane p50 11–33 ms, p95 under 45 ms;
  - exactly 50 aggregates released, then 3,293 refused as `RELEASE_DENIED`: the per-grant
    disclosure budget held under load;
  - no other refusal or failure;
  - second half against first: memory +3.3 MiB, threads +0.1, open files −0.2, database
    connections 0, so nothing grew without bound;
  - no confined-step process left afterwards.

## 11. Resources

- The GB10 has no MIG or GPU memory partitioning. GPU budgets are admission and scheduling only:
  unified-memory reservations, one-job GPU pools, and K3s time-slicing in orchestrated mode.
- Hard per-step limits are memory, CPU quota, processes, CPU seconds, output size and a timeout.
- New jobs and artifacts are refused below 20 GiB of free disk.
- Each limit is labelled hard, admission, scheduling or estimate (`pel_core.budgets`).
- Peak extra memory measured: Qwen4 planner bench 1.5 GiB (model already loaded); vision bench
  55 GiB (model load).

## 12. Defects

- **Fixed in final stabilization**, each with a regression test that fails on the old code:
  - Ollama raised a raw transport error when its server was down;
  - the ask result's intent list was a hand copy, so a new intent broke every result;
  - an unknown egress destination was refused before it was audited;
  - `run_confined` would start any module;
  - the HR engine leaked connections on close;
  - the tool reference said no tool was open-world;
  - the image scan reported the K3s binary as clean;
  - the regenerated image scan dropped its assessment;
  - the planner under pressure answered `text_task` with no steps (made deterministic).
- **Earlier defects** were fixed in stabilization: R01–R58 (`docs/MVP_REMEDIATION_PLAN.md`).
- **Open known issues**: `docs/references/KNOWN_ISSUES.md`. The main ones:
  - image pins need refreshing (an image download, so it waits for approval);
  - under pressure, Qwen4 may substitute a listing (harmless);
  - one intermittent offline-test failure was seen once and not reproduced in four runs
    (unidentified).

## 13. Install, operations and what the owner still has to do

Install: `docs/INSTALL.md` (Spark and Mac), configuration `docs/CONFIGURATION.md`, backup and
restore `docs/BACKUP_AND_RECOVERY.md`. The restore drill passed on 2026-12-23 at schema 0021
(section 9 repeats it on the final revision).

Owner actions, none of which this project can do itself:

1. **Disk encryption** on the Spark, before any sensitive data (R37).
2. **An independent security review.**
3. The **reboot check** for K3s, when it suits EchoMind.
4. The **calendar ICS link**, to verify E5b's last part on the real service.
5. **Approval of the image pin refreshes** in `docs/IMAGE_SCAN.md` (downloads).
6. **Authorization to push** the branch, which also turns GitHub's x86 CI job green again, and
   to tag the baseline publicly.

## 14. Final remediation (ADR-0032), 2026-12-24

An end-to-end read of the code after `v0.2.0` (four reviewers, each finding checked in the code)
found defects no test caught. The owner asked for all of them to be fixed before Stage 2. Every
fix below has a test that fails on the code before it (shown by running it there).

### 14.1 Defects fixed

| ID | Defect | Fix | Regression test |
|---|---|---|---|
| S1 | A stored job result was released after its grant was revoked, expired or replaced | released only under the live grant it was made under, while every tool in it is still permitted | `tests/services/test_remediation_results.py` (4), `tests/unit/test_remediation_security.py` |
| S2 | A workflow sent a Telegram message with the notification permit withdrawn | Cedar asked when sending, in workflows and the notification job | `tests/services/test_remediation_notify.py` |
| S3 | An operator saw other tenants' security incidents | list and alert scoped to the operator's tenant | `test_final_console_catalog.py::test_an_operator_sees_only_their_own_tenants_incidents` |
| S4 | The console's database role could clear a revocation | trigger: a revocation is final except for `pel_migrator` (migration 0023) | `test_p8_console.py::test_the_console_role_cannot_undo_a_revocation` |
| S5 | L3 text reached the embedding model | L3+ documents are not indexed | `test_p5_documents.py::test_restricted_documents_are_never_indexed_or_shown_to_a_model` |
| R1 | Cancelling an image left its ComfyUI prompt rendering | the step is asked to stop first and removes its own prompt | `test_isolated_steps.py::test_cancelling_an_image_step_stops_its_own_comfyui_prompt` |
| R2 | Every job had a fixed 10-minute deadline (the coder may run 15) | per-capability deadlines in the pool file; the gateway refuses ones too short | `tests/services/test_remediation_recovery.py` |
| R3 | After a lost worker, work that may have released, stored or sent something was re-run | only replayable capabilities are re-run | `tests/services/test_remediation_recovery.py` (8 cases) |
| R4 | Steps ran without their CPU and memory caps when no user scope existed | real mode refuses; the gateway and the step refuse to run | `test_isolated_steps.py::test_a_step_without_its_kernel_caps_does_not_run`, `test_settings.py` |
| R5 | Step processes, folders and job reservations outlived a crashed gateway | steps die with the gateway; a gateway taking control cleans up | `tests/unit/test_remediation_cleanup.py`, `test_remediation_recovery.py` |
| R6 | An OpenShell computation could not be stopped mid-run | watched `sandbox exec`; the sandbox is deleted on cancel | unit test and device test on the real OpenShell |
| — | HR record views did not name their department in the audit | `AuditEvent.resource` (an identifier) | `test_hr_managed_view.py` |
| — | A stored `.pptx` was listed in the viewer but returned 404 | shown as its slides' text through the confined extractor | `test_p8_viewer.py::test_a_presentation_is_shown_as_its_slide_text` |

Found while validating the fixes, and fixed the same way:

- **A closing gateway kept a running job alive** (a 10-minute live session held its pool's only
  slot until the process exited): on close, a running job now stops at once; replayable work goes
  back to the queue, other work fails as `gateway_stopped`
  (`test_remediation_recovery.py::test_a_stopping_gateway_ends_its_running_jobs_at_once`).
- **Worker ids were the same in every gateway process**, so leases were fenced as if an old and a
  new gateway were one worker: ids now carry the pid and a random tag.
- **Test hygiene** (no product change): tests that revoke a grant leave a live one; the browser
  harness is stopped gracefully and revokes its own leftover grants; the sign-out browser test
  waits for the signed-out page; the GitHub ARM job's sandbox probe uses its own home.

About 15 stale or contradictory documents were corrected (K3s, Qwen3.6, Tailscale, encryption in
transit, CI, planner tools, tool count, ADR-0029's missing section); the traceability summary was
recounted from its rows (543 rows, none mandatory-missing).

### 14.2 Test results on one revision

Code revision **`276ae08`** (2026-12-24). Later commits change documentation only.

| Suite | Command | Result |
|---|---|---|
| Lint, types, offline tests, secret scan | `make check` | **1452 passed**; ruff and mypy clean (366 files); secret scan clean |
| Services (PostgreSQL, Keycloak, Qdrant) | `make test-services` | **383 passed** (4 min 58 s) |
| Browser (Playwright, per role) | `make test-browser` | **18 passed**, four runs in a row, nothing left behind |
| Device (GB10, both sandboxes, K3s mode, drills) | `make spark-smoke` | **72 passed** (53 min 30 s), none skipped, no model app left running |
| K3s | `make k3s-verify` | **11 passed**; Ollama 5.8 s, vLLM 94.5 s, ComfyUI 7.9 s to ready |
| Release evidence | `make release-check` | **PASSED**: backup at schema 0023 restored, audit chain intact (79,282 events), 2,672 receipts; warnings are known test residue |
| Stability, 30 minutes with the model | `tools/soak.py --minutes 30 --with-model` | **PASSED**: 16,448 calls, 289 real `generate_text` through confined steps (p50 1.04 s, p95 1.31 s); exactly 50 aggregates released, then 3,285 `RELEASE_DENIED` (the budget held); no other refusal or failure; second half against first: memory +2.9 MiB, threads +0.3, files +0.2, database connections 0; checked afterwards: no step process, gateway, model container or scratch folder left (`var/soak/soak-20261224T022348Z.json`) |
| Mac to Spark, a real MCP host | Claude Code on the owner's Mac over Tailscale | **PASSED** on 2026-12-30, on the later commit `85fdb02` (docs/STATUS.md), tagged `v0.3.0`. The previous Mac check (2026-12-23, `v0.2.0`) passed on the code before this remediation |

Device timings from this run: `generate_text` cold 97.7 s, warm 1.1 s; vLLM planner ready after
99 s (71.7 GiB), a structured call 6.79 s; `ask` 197 s cold; the Qwen3.6 fallback answered in
260 s; image analysis 110 s cold; live vision first observation 110 s, then 1.11 s median per
frame (0.90 frames/s); presentation review 114 s; agent 178 s; coder 203 s (all including cold
starts). Failed, skipped or blocked: none in these suites.

### 14.3 Still open

Owner actions (unchanged): disk encryption (R37) and an independent security review before any
real sensitive data; the K3s reboot check; the calendar ICS link (the calendar stays off until it
is configured); image pin refreshes (R58). Code limits recorded in `docs/LIMITATIONS.md`: the role
re-check inside the release window, external anchoring of the audit log (audit D7), the per-field
budget lock (audit D4), and two bounded prompt-injection paths.
