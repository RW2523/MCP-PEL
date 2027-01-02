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
| P1 Synthetic vertical slice | **done**; A12 (Mac test with Claude Code over Tailscale HTTPS) passed 2026-12-21 |
| P2 Identity, policy, ledger, receipts | **done**, P2.8 included (Tailscale HTTPS switched on 2026-12-21) |
| P3 Registry, lifecycle, jobs, artifacts | **done** (P3.1–P3.7); exit gate met on mock and local services, see `docs/STATUS.md` |
| P4 Real inference adapters | **done** (P4.1–P4.5 device-verified: Ollama, `generate_text`, saved state and retention, hardened vLLM planner with eviction, planner connected to execution via `ask`). TensorRT-LLM deferred (blueprint: later) |
| P5 Media, vision and private knowledge | **done** (P5.1–P5.4; exit gate met on this Spark) |
| P6 Workflows, PCAD, scheduling, benchmarks | **done** (P6.1–P6.4; exit gate met, see docs/BENCHMARKS.md) |
| P7 Agent workers (training, quantization skipped by the owner; txt2kg deferred) | **done** (P7.1–P7.3; OpenShell agent sandbox device-verified, ADR-0017) |
| P8 Operator console, approvals, playground, managed viewer | **done** (P8.1–P8.5; ADR-0018) |
| P9 Hardening and release | **done as far as this project can take it** (P9.1–P9.5); open gates in `docs/RELEASE_GATES.md` |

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
| P2.8 TLS and tailnet bind | **done**: Tailscale HTTPS on `spark-3300.taildeea10.ts.net` (owner steps done 2026-12-21); the Mac test used it |

## Planning model

| Part | State |
|---|---|
| Research and GB10 compatibility findings | done (`docs/references/MODEL_SELECTION.md`) |
| Model-agnostic inference interface, loopback OpenAI-compatible client | built, **mock-tested** |
| Plan validator (model output as untrusted input) | built, mock-tested |
| PEL-Bench harness and 29 scenarios (12 in v1, 17 in v2) | built; harness self-checked with scripted mocks |
| Step A: Qwen3.6-35B-A3B-FP8 on vLLM, PEL-Bench | **done 2026-12-20**: completion 1.0, security pass 1.0, p50 0.57 s (thinking off). Server stopped |
| Step B: Qwen4-35B-A3B-FP8 on vLLM nightly, PEL-Bench | **done 2026-12-20**: every rate 1.0 (effort off and low), p50 1.22 s. Server stopped |
| Step C: Qwen4-35B-A3B NVFP4 (NVIDIA 46.9 GB, RedHat 65.1 GB) | awaits approval |

## P3 slices

| Slice | State |
|---|---|
| P3.1 Durable jobs: state machine, PostgreSQL store with leases and fencing, reconciliation, cancellation, outbox, worker | **done**, service-tested (21 tests, mutation-checked) |
| P3.2 Job tools (`submit_mock_task`, `get_job_status`, `cancel_job`, `get_job_result`) reauthorized per call; in-process worker | **done**, service-tested over HTTP with real tokens (12 tests) |
| P3.3 Execution grants: reauthorize every attempt (registry + Cedar), sign a short-lived grant bound to job, attempt, capability and request; worker verifies before running | **done**, service-tested (11 tests, 6-point mutation check fully caught) |
| P3.4 Private artifact store: server-chosen random file names, atomic temp-to-final writes, owner-scoped digest-checked reads, expiry, sweeper | **done**, service-tested (22 tests); no MCP tool yet (artifact access stays denied until P8) |
| P3.5 Adapter SDK contracts, manifest schema (committed, drift-tested), lifecycle state machine, `ensure_ready` with per-app lock and leases, idle stop, bounded back-off, mock adapter, shared contract suite | **done**, mock-tested (90 tests; 6-point mutation check fully caught); lifecycle state in memory until P4 |
| P3.6 Resource reservations: accounting against total memory minus headroom plus a live `MemAvailable` check, one advisory lock, expiry reclaim, renewal; lifecycle reserves an app's peak before start; jobs reserve per attempt and wait without spending attempts | **done**, service-tested (10 tests; mock numbers) |
| P3.7 Worker isolation (ADR-0010): separate executor process confined by Landlock (files, TCP, signals), seccomp (no sockets, no io_uring/ptrace/bpf/mounts) and rlimits; no program execution; empty environment; timeout and cancel kill the process group | **done**, device-tested on this Spark (7 tests; 7-point mutation check fully caught) |

## P4 slices

| Slice | State |
|---|---|
| P4.1 Ollama: own container (pinned, loopback, no internet route, read-only own model copy, capped), model identity check against the lock file, `chat` and `embed` with allowlist and bounds | **done, device-verified** (Qwen4 text and vision, nomic embeddings on the GB10) |
| P4.2 `generate_text` as a gateway capability through jobs, lifecycle and reservations | **done, device-verified** (through the gateway on the GB10: cold 93 s, warm 0.5 s; ADR-0011) |
| P4.3 Lifecycle state persisted in PostgreSQL; crash recovery; job-row retention and purge | **done, device-verified** (crash recovery stops a leftover Ollama container on the GB10) |
| P4.4 vLLM adapter for the planner (Qwen4-35B-A3B-FP8), hardened profile, eviction of idle apps for memory | **done, device-verified** (ready in 123 s with Ollama evicted first; about 76 GiB held) |
| P4.5 Planner connected to live execution (`ask`: plan → validate → each step through the gateway → bounded replan → grounded answer); planner gaps from the audit (D2) fixed | **done, device-verified** with the real Qwen4 (ADR-0012) |

## Audit (2026-12-21)

An end-to-end read of the whole codebase found 17 defects, all fixed with regression tests, and
11 findings deferred with reasons (`docs/AUDIT_2026-12-21.md`).

## P5 slices

| Slice | State |
|---|---|
| P5.1 Managed private artifacts: `store_artifact` (PNG and UTF-8 text; PNG structure, checksums, limits, no animation, all metadata stripped; text without hidden control characters), `list_artifacts`, `delete_artifact`; handles and metadata only, never bytes; owner-scoped; periodic sweep | **done, mock-tested** (real PostgreSQL, Keycloak and store) |
| P5.2 `analyze_image`: Qwen4 vision through MCP-PEL's Ollama over the owner's PNG artifacts; labels L3+ refused; closed output (caption, objects, visible-text flag); output validated | **done, device-verified** (red image described; written instructions described as text, nothing else ran) |
| P5.3 Document search with citations: Qdrant (approved, hardened, loopback), registry as the access authority, tenant filter, allowed-ids filter and per-hit re-check, labels decide excerpts, checked cited answers (ADR-0013) | **done, device-verified** (citation precision 1.00, 6/6 grounded, cross-tenant denial shown) |
| P5.4 ComfyUI: hardened image on the vLLM PyTorch, one reviewed template pinned by SHA-256, typed parameters only, identity and output checks, own-job cancellation, output as the owner's private artifact (ADR-0014) | **done, device-verified** (512×512 in 4–8 s, about 5.3 GiB, owner-only) |
| Artifact read API for the managed viewer | P8 (with the viewer) |

## P6 slices

| Slice | State |
|---|---|
| P6.1 Workflow templates, DAG validator, engine with per-node authorization and child grants, final denials, bounded fallbacks, parallel branches within reservations, label and lineage propagation (ADR-0015) | **done, device-verified** (G06 with the real Qwen4) |
| P6.2 Scheduler: admission limits per person (8) and tenant (32) under a lock, repeats never refused, fair claiming (fewest recent starts first), two workers, per-job systemd scope with process and memory caps (audit D3; at first only for the test job, since ADR-0029 for every model, document and image step), overload queued not overcommitted (G07) | **done** (real PostgreSQL; scopes verified on this Spark) |
| P6.3 `compare_privately` (one bit, per-cohort cap against bisection), PCAD ranking with a policy dry run, fixed predicate answers in `ask`, approvals bound to the plan digest with operator-only decisions (ADR-0016) | **done** (real PostgreSQL and ledger) |
| P6.4 Baselines B1–B3 and B6 with two ablations, 30 repeats, 95% intervals, canary and exposure counts, refusals reported (G10) | **done** (measured on this Spark) |

## P6 exit review

| Blueprint test or gate | Result |
|---|---|
| G06 three-capability workflow end to end | met on the GB10 (real Qwen4) |
| Adapter unavailable mid-run → replan with no permission growth | met (fallback inside the template; offline and service tests) |
| Grant revoked mid-run → remaining steps and the release stop | met (service test) |
| Parallel branches respect reservations | met (engine test) |
| G07 deliberate overload → queued or rejected, no OOM, others unaffected | met (service tests) |
| G10 benchmark with repeated trials, intervals, canary counts, failure cases | met (docs/BENCHMARKS.md) |
| Exit gate: real numbers from this Spark, including where PEL is slower or refuses | met |

## P7 slices

| Slice | State |
|---|---|
| P7.1 OpenShell 0.1.12 installed from pinned, checksum-verified ARM64 binaries (0.1.13 has no Docker driver, #6705); gateway as a user service on 127.0.0.1 with mTLS (client certificate from MCP-PEL's CA), telemetry off, no bind mounts, images by digest; reviewed sandbox policy (no network rules, Landlock required, UID 1500); `tools/openshell_setup.py`, `make openshell-verify` | **done, device-verified** (9 boundary tests from inside the sandbox) |
| P7.2 Agent runner (`run_agent`, `list_agents`): reviewed profiles, one validated action per turn, every call authorized for the owner (re-resolved per call; gateway or child grant via the shared `StepRunner`), denial, turn and time budgets, `compute` by reference in OpenShell, grounded answers, releasable-label ceiling (ADR-0017) | **done**: mock-tested (32), service-tested (8, real stack), device-verified with the real Qwen4 |
| P7.3 Found in passing: outside DNS from MCP-PEL's own containers (masquerade off did not stop it) → dead resolver for every model container and stack service | **done**, verified on the Spark; regression tests |
| Training (Unsloth), quantization (Model Optimizer) | deferred: owner skipped them in P7 |
| txt2kg knowledge graph | deferred: Qdrant + Ollama cover the need |

## P8 slices

| Slice | State |
|---|---|
| P8.1 Authority split: `pel_console` role (registry, job metadata, app state, audit; approval decisions only), Keycloak web clients with their own audiences, operator identity, policy-loader rules keeping admin and data apart, artifact access only for the managed viewer | **done**, service-tested |
| P8.2 Console process: OIDC code + PKCE sessions held server-side, CSRF and Origin on writes, Cedar per action, tenant scoping; status (measured), jobs (metadata), approvals (no self-approval), audit (chain verified), policy playground (changes nothing) | **done**, service-tested (17) |
| P8.3 Managed viewer in the gateway: own client, cookie and recipient profile; Cedar and ownership on every read; audited; sandboxed content headers | **done**, service-tested (8) |
| P8.4 React/TypeScript console and viewer (no inline script or style) | **done**, built |
| P8.5 Browser tests per role through the real sign-in; every UI check backed by a direct API call | **done** (10/10; mutation-checked) |

## P9 slices

| Slice | State |
|---|---|
| P9.1 The blueprint's ten security families mapped to tests (read from the code); new tests for the gaps: spoofed identity headers, key rotation, workflow cancellation, logs, idle viewer, playground against real decisions | **done** (`docs/SECURITY_TESTS.md`) |
| P9.2 SBOM (CycloneDX 1.6, 151 components) and licence report from the pinned locks, drift-checked | **done**; vulnerability scan waits on the owner's choice |
| P9.3 Encrypted backup and restore drill; failure drills (PostgreSQL, OpenShell, Keycloak); fixed 503 for any unhandled error (found by the drills) | **done**, drills and backup PASSED on this Spark |
| P9.4 Install guide, compatibility matrix, limitations, threat model, README, `.env.example` | **done** |
| P9.5 Release demonstration, steps 1-5, recorded with the models on the GPU | **done** (`docs/DEMO_2026-12-21.md`) |

## Next unfinished task

Updated 2026-12-31. What each tool is, and the evidence for it: [CAPABILITY_INVENTORY.md](CAPABILITY_INVENTORY.md).
The whole picture: [STAGE2_ACCEPTANCE_REPORT.md](STAGE2_ACCEPTANCE_REPORT.md).

**Final acceptance phase since 2026-12-31. The one list of open work: [FINAL_ACCEPTANCE_CHECKLIST.md](FINAL_ACCEPTANCE_CHECKLIST.md)**
(states, exact commands, recommended choices, acceptance criteria). The scope is frozen at 81 tools.

Next: the owner's Mac check (part D), the virtual machine install (A1) and the cooling gate (B0). Without the owner nothing is left
except watching for a NOCA release after v0.0.2.

### History, 2026-12-21

(History, 2026-12-21: the Tailscale steps, the Mac test and the dependency scan below were done
the same day; see the later sections.)

Stabilization (2026-12-21) is done as far as it can go without the owner: see
`docs/MVP_ACCEPTANCE_REPORT.md`. The owner decided the yes/no cap (per tenant, R36, done), grant
issuance (`pelctl issue-grant` only, R31/R47, done), the OSV dependency scan (done, clean) and the
Qwen3.6 device run (done, 3/3). Still waiting on the owner: the Tailscale steps and the Mac test,
encryption at rest on the Spark (R37), an independent review, and whether to publish.

The Mac test (A12) passed on 2026-12-21 and the owner approved the baseline: tagged `v0.1.0`.

## Extended phases (after v0.1.0)

| Phase | State |
|---|---|
| E1 Unified resource manager and observability (ADR-0020) | **done**: E1.1 collector device-verified on the GB10; E1.2 console system view, alerts, `/metrics` service- and browser-tested; E1.3 storage quotas and operator commands (unload, clean-up) service- and browser-tested |
| E2 Worker pools on the existing job system (ADR-0021) | **done**: pools and priorities from the reviewed `pools/worker_pools_v1.toml` (migration 0015), claims by priority with aging then fairness then age, per-pool caps under a lock, pool backpressure, memory floor before claiming, fenced checkpoints; service-tested, throughput measured on the GB10 |
| E3 Sandbox backends and coder (ADR-0022, ADR-0023) | **done**: confined backend beside OpenShell, one boundary suite (both pass on the device), per-profile memory and time limits, `PEL_AGENT_SANDBOX` (default openshell, no fallback), measured comparison. Coder profile `coder_v1` (owner approved 2026-12-22): owner-registered repositories, workspace held as data, tests in the sandbox, diffs as private artifacts, approval-gated local branch commits (migration 0016); device-verified with Qwen4 and OpenShell |
| E4 Live vision sessions (ADR-0024) | **done on the Spark**: `vision_session` jobs in the vision pool, frames posted by the person's signed-in managed viewer and held in memory only (newest wins, never stored), Qwen4 observations released like `analyze_image`, owner re-checked every 5 s; device-verified on the GB10 (0.81 s per frame). The viewer is served on the tailnet (owner approved 2026-12-22) and checked over the tailnet name from the Spark; the Mac's own browser is the remaining check |
| E5a Internal agent workflows (ADR-0025) | **done**: scheduled tasks (rows that run ordinary jobs through the one authorization path under a live grant, migration 0017) and presentation review (`.pptx` artifacts, migration 0018; `extract_presentation` in the confined sandbox; `review_presentation_v1` template, device-verified with Qwen4). NemoClaw, OpenClaw and Hermes read and not installed |
| E5b External-effect workflows (ADR-0027) | **built**: egress gateway (`PEL_ENABLE_EGRESS`, off by default), `read_news_feeds` (device-verified over the real internet), `send_agent_notification` (exact-text approval, owner's chat only), `propose_meeting_times` (read-only ICS, fixed-rule slots), standing approvals (migration 0019), `news_digest_v1` and `meeting_proposals_v1`. Telegram device-verified with a real message (2026-12-22); the calendar on the real service waits on the owner's ICS link |
| E6 Orchestrated mode (ADR-0028) | **done on the Spark**: owner-installed K3s v1.36.8+k3s1 (reviewed `sudo deploy/k3s/install.sh`; pinned, offline, not at boot), host firewall guard, admission policy `mcp-pel-pods`, default-deny network policy, two narrow identities, NVIDIA device plugin v0.20.2 (4 GPU shares); `PEL_ORCHESTRATOR=k3s` runs Ollama as a Deployment behind the same adapter and lifecycle; operator actions 81–90 in the console only (views, plus scale, drain and restart requests the gateway carries out between jobs, migration 0020). vLLM and ComfyUI also run as Deployments (reviewed profiles; `make k3s-verify` 11/11 after the owner's installer re-run, 2026-12-23). The reboot check waits for the owner |
| E7 Resource-aware planning (ADR-0026) | **done**: measured, rounded `Forecast` (app outlook, pool load with admission's rule, 7-day run history, GPU temperature); `estimate_job_resources`; workflows take reviewed fallbacks at once when a model cannot run; admission and policy still decide. Device-verified on the GB10 |

| Final stabilization (ADR-0029, ADR-0030, ADR-0031) | **done**: a confined process per model, document and image step with kernel budgets; severe-violation incidents with job quarantine and console alerts; the shared adapter contract on the real adapters; the planner over every approved tool, under resource pressure (`unavailable_now`) and with the Qwen3.6 fallback; PEL-Bench v4, v5 and a vision set on the GB10; Prometheus and Grafana on loopback; the console Catalog and Security tabs; the HR managed view (owner decision 2026-12-23); OSV and Trivy scans; final acceptance in `docs/EXTENDED_ACCEPTANCE_REPORT.md`; the Mac check passed on the final revision (2026-12-23) and the baseline is tagged `v0.2.0` locally |
| Final remediation (ADR-0032) | **validated on `276ae08` except the Mac check** (offline 1452, services 383, browser 18 x4, device 72, K3s 11, release check and 30-minute soak passed; extended report section 14); the Mac check and the `v0.3.0` tag wait for the owner: stored results and notifications re-authorized when they leave; tenant-scoped incidents; revocations final in the database (migration 0023); no L3 embeddings; image cancel stops its ComfyUI prompt; per-capability deadlines and no replay of uncertain work (pool file); steps fail closed without their caps; crash cleanup and steps that die with the gateway; OpenShell mid-run cancel (device-tested); HR audit names the department; decks viewable as slide text. Each fix has a test that fails on the old code |

| F1 foundation and essential capabilities (ADR-0033) | **built and tested** on branch `stage2-f1`: twelve self-service, preview, access, document and embedding tools; emergency stop; PDF, Word and Excel uploads read in a confined step (PDF via poppler's `pdftotext`); lineage and a console view (migrations 0024-0027). Device-verified: a scan read by Qwen4, a PDF, embeddings. Unit, real-kernel and services tests for each |
| F2 TensorRT-LLM and backend selection (ADR-0034) | **built and device-verified** on branch `stage2-f1`: TensorRT-LLM 1.3.0rc13 serving Qwen3-8B FP8 in a hardened, telemetry-off container behind confined steps; one text operation (`llm.chat`) for vLLM and TensorRT-LLM; `generate_text` `preference` (quality keeps Qwen4, speed follows measurements); `list_inference_backends`, `compare_inference_backends`, `benchmark_model`, `evaluate_model`; measured against vLLM (same weights) and Ollama. Qwen4 and Qwen3.6 do not run on this TensorRT-LLM; Qwen3-8B is not a planner (PEL-Bench 0.545) |
| W3 video generation (ADR-0038) | **built**; device-verified at 480p, from text and from a picture, up to 5 s (2026-12-31, heat pauses in ADR-0053); 720p off: Wan 2.2 TI2V 5B (owner-approved download) on MCP-PEL's ComfyUI from two reviewed templates; MP4 artifacts (migration 0031); viewer playback with byte ranges and explicit download; workspace Video card |
| W3 knowledge graph and Knowledge screen (ADR-0037) | **built and device-verified** on branch `stage2-f1`, except video generation: graphs in PostgreSQL (owner decision, migration 0030) built by Qwen4 with grounded triples, queried by entity, GraphRAG answers withheld unless they trace; the workspace Knowledge screen (files, documents, graphs, cited answers, SVG graph view, images) through one allowlisted tool relay. Video followed in ADR-0038 |
| W2 conversations (ADR-0036) | **built and device-verified** on branch `stage2-f1`: conversations, history, search, rename, delete, projects, cross-device; each message one gateway call (auto → `ask`, text → `generate_text` with bounded context); answers stored as job references only and fetched again (revocation withdraws them); stop, retry, preview, receipt check; safe Markdown, table and code renderer; opt-in notes (`workspace_memory`); migration 0029. Real planner and text model on the GB10 |
| W1 workspace foundation (ADR-0035) | **built and tested** on branch `stage2-f1`: the private workspace at `/workspace` on the gateway (React, TypeScript, Tailwind; own PWA), its own Keycloak client, server-side sessions, CSRF, per-session rate limit; the person's tools, models and backends from `GatewayService` under the same policies as MCP; preferences (migration 0028); own sessions list and sign-out; offline start-up. On the tailnet since 2026-12-24 (owner approved) |

Prometheus and Grafana were adopted in final stabilization (owner approval, ADR-0030); Node
Exporter and a GPU exporter were not (the console's `/metrics` already carries those readings).

Heat guard (2026-12-26): GPU pools wait at 80 °C and stop at 90 °C (`pel_core.system.heat`); no GPU work runs until
the owner's cooling check.

| Stage 2, 24 to 27 December | State |
|---|---|
| W4 Automation screen (ADR-0039) | built, browser-tested |
| NOCA step N1 (ADR-0048) | **built** with a simulated target: reviewed target files, effects judged by rule, an approval to start and one for each submission, screenshots as private files, the Browser tasks card; migration 0037. Service- and browser-tested. NOCA is not installed; no real computer is controlled |
| ADR-0049 JPEG scans and scanned PDFs | built; service- and browser-tested; read correctly by the real Qwen4 after a fix (2026-12-29); the `ocr` pool puts them, and workflows, behind the heat guard; migration 0038 |
| D1 SDK, importer, bridge, preview, cache (ADR-0040 to ADR-0043) | built, tested with synthetic servers and files; third-party servers need approval |
| W5 mobile and live (ADR-0044) | built, browser-tested with a fake camera |
| W6 validation | done on the Spark; real devices open |
| AP1–AP4 application API (ADR-0045) | built; service- and browser-tested; on the Spark only |
| ADR-0046 graph evidence, contradictions, cut-offs, export | built; service- and browser-tested; run with the real Qwen4 (2026-12-29) |
| A1 speech and voice (ADR-0050) | **built**: `transcribe_audio`, `generate_audio`, voice sessions with the workspace microphone; migration 0039. Service- and browser-tested (fake microphone); the real models run on the Spark's processor. Since 2026-12-31: answers in parts, words while talking, spoken job notices. Full duplex is not built |
| ADR-0051 recorded video | **built** (2026-12-31): `analyze_video`, `process_video`; service- and browser-tested; one short film with the real Qwen4 |
| ADR-0052 private applications | **built** (2026-12-31): `list_private_apis`, `invoke_private_api`; service-tested with a made-up application; none registered |
| Auto: general questions | fixed 2026-12-31: intent `general_question` and the fixed rule `settle_general`; PEL-Bench v6 33 of 33 with the real Qwen4 |
| ADR-0054 to ADR-0058 | **built** (2026-12-31): collections, retrieval strategies, cited summaries and comparisons, coder test output, graph deletion, extended planner (off), Structured output screen; service- and browser-tested with a scripted model |
| ADR-0059 planner speed switches | **built** (2026-12-31), all off; tested without a GPU; none measured. Next: B0, then part H of the final acceptance checklist |
| ADR-0060 tools in the chat | **built** (2027-01-01): mode `assistant`, Tools menu, Execution panel, new look; migration 0041; service- and browser-tested with a scripted model. Real-model questions: `docs/BENCHMARKS.md` |
| ADR-0061 model stays loaded, previews in the page | **built** (2027-01-01); service- and browser-tested with scripted models |
| ADR-0062 VoiceChat experiment | built and tested on the GB10 (2027-01-02); **does not pass** (tools 10 of 20, delay grows); not connected to MCP-PEL |
| ADR-0063 written answers as they are written | **built** (2027-01-01); service- and browser-tested with a scripted model |
| ADR-0047 `generate_structured_output` | built; service-tested; three examples right with the real Qwen4 (2026-12-29) |

Waiting on the owner: whether agents should default to the confined backend. To use the coder on
a real repository, the owner registers it in `~/.config/mcp-pel/coding_repositories.toml` (see
`deploy/coding/repositories.example.toml`) and adds the role with `pelctl add-role`.

Optional later work, each needing the owner's decision: training and quantization, txt2kg,
NVFP4 (step C), and OpenShell above 0.1.12 once its Docker driver ships.
