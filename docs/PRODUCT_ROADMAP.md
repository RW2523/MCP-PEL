# MCP-PEL product roadmap: Stage 2 reconciled with the implementation (2026-12-24)

Requirements: [PRODUCT_COMPLETION_REQUIREMENTS.md](PRODUCT_COMPLETION_REQUIREMENTS.md) (all of
Stage 2) and [WORKSPACE_REQUIREMENTS.md](WORKSPACE_REQUIREMENTS.md). This file classifies each
requirement against the code as it stands, orders the work and says what each phase needs from
the owner. It is the progress tracker for Stage 2: update it after every phase.

**Gate.** Stage 1 (final remediation, ADR-0032) must pass its acceptance criteria and be tagged
before any Stage 2 implementation starts (owner, 2026-12-24).

**Classes.** *verified* = run on this Spark; *implemented* = built and tested off the device;
*partial* = part built (the gap is named); *missing* = not built; *blocked* = cannot proceed (the
evidence and a proposed resolution are named); *deferred* = deferred by the owner.

## 1. Authoritative capability inventory (generated from the code)

`pel_core.catalog.all_groups()` (the same list behind `docs/TOOL_REFERENCE.md`, the console
Catalog and the annotation test) registers **36 MCP tools, all unique**. The "38" reported earlier
in conversation was a counting mistake (also noted in `docs/REQUIREMENTS_TRACEABILITY.md`). Which
of the 36 a person sees depends on role, grant and settings: an analyst with every feature on saw
27 on the Mac (2026-12-23); `submit_mock_task` exists only with `PEL_ENABLE_MOCK_JOBS`.

| Group | Enabled by | Tools |
|---|---|---|
| Private data | always | list_capabilities, compute_privately, compare_privately |
| Jobs | always (`submit_mock_task` tests only) | submit_mock_task, get_job_status, cancel_job, get_job_result |
| Private files | always | store_artifact, list_artifacts, delete_artifact |
| Local inference (Ollama) | `PEL_ENABLE_LOCAL_INFERENCE` | generate_text, analyze_image |
| Planner (Qwen4 on vLLM) | `PEL_ENABLE_LOCAL_INFERENCE` | ask |
| Image generation (ComfyUI) | plus `PEL_ENABLE_IMAGE_GENERATION` | generate_image |
| Document search (Qdrant) | plus `PEL_ENABLE_DOCUMENTS` | index_document, search_documents, answer_from_documents, list_documents, delete_document |
| Live vision | plus `PEL_ENABLE_VIEWER`, `PEL_ENABLE_LIVE_VISION` | start_vision_session, get_vision_observations, update_vision_session, stop_vision_session |
| Coder changes | agents, a coder profile, a registered repository | apply_code_change |
| Presentations | the confined sandbox | extract_presentation |
| Egress | `PEL_ENABLE_EGRESS` and the owner egress file | read_news_feeds, send_agent_notification, propose_meeting_times |
| Workflows | templates whose tools are enabled | run_workflow, list_workflows |
| Agents | `PEL_ENABLE_AGENTS` and the planner | run_agent, list_agents |
| Resource estimates | any job tool | estimate_job_resources |
| Schedules | any schedulable tool | schedule_task, list_schedules, cancel_schedule |

Other interfaces today: the operator console API (`/api/v1/...`: status, system, alerts, jobs,
approvals, audit, registry and revocation, policy simulation, catalog, incidents, operator
commands, orchestration) and the managed viewer API (`/viewer/api/...`: session, artifacts, HR
records, live vision). Neither is a general application API.

## 2. Classification

### F1: foundation completion (section 3)

| Requirement | Class | Evidence or gap |
|---|---|---|
| CPU budget management | verified | step `CPUQuota` and `RLIMIT_CPU`, container `--cpus`, K3s limits (ADR-0029 device test) |
| GPU admission and scheduling | verified | reservations before a model starts, one-job GPU pools, K3s time-slicing; **no hard GPU limit exists on the GB10** (no MIG) |
| Unified memory management | verified | ledger against measured `MemAvailable`, eviction, step `MemoryMax` |
| Storage quotas and cleanup | implemented | artifact quotas, `DiskGuard`, sweeps, crash cleanup (R5) |
| Isolated execution workers | verified | a confined process per model, document and image step (ADR-0029, 71/71 device run) |
| Persistent worker scaling and draining | implemented | `pel.worker_controls` saved and reloaded (E6) |
| Docker deployment | verified | every device run |
| Kubernetes application compatibility | verified | Ollama, vLLM, ComfyUI as Deployments (`make k3s-verify`) |
| Kubernetes networking fix on the running system | partial | `route_localnet` fix verified; **the reboot check waits for the owner** |
| Prometheus and Grafana | verified | ADR-0030 |
| Authorized model fallback | verified | Qwen3.6 fallback planner; reviewed workflow fallbacks (E7) |
| Emergency stop | implemented (F1) | one flag (migration 0025): claims and schedules refuse, jobs cancelled, models stopped, only read-only tools answer; only `pelctl resume` lifts it |
| Permission revocation | verified | grants, devices, in-flight work, stored results (ADR-0032) |
| Secure multi-format file ingestion | verified (F1) | PDF, DOCX, XLSX checked on upload and read in a confined step (PDF via `pdftotext`, device-verified); PNG scans read by Qwen4; JPEG and scanned PDFs without text still missing |
| Data lineage tracking | implemented (F1) | `pel.lineage_edges` per finished job (migration 0027) and a console view; a person-facing view belongs to W2 |
| Planner cancellation and deadlines | implemented | per-capability deadlines (R2); a model call is not cancellable mid-request |
| Real resource forecasting | verified | E7 (ADR-0026) |
| Application start, stop and recovery | verified | lifecycle manager, crash recovery and cleanup (R5) |
| Hard limits vs admission vs estimates | implemented | ADR-0029 budget table; console Resource budgets panel |
| OpenShell stays the agent default | verified | `PEL_AGENT_SANDBOX=openshell` |

### Essential capabilities (section 4)

| Tool | Class | Reuse |
|---|---|---|
| list_models | implemented (F1) | reviewed model list kept equal to the deployment by a test |
| get_model_status | implemented (F1) | the lifecycle outlook |
| generate_embeddings | verified (F1) | the caller's own text only; device-verified with nomic-embed-text |
| analyze_document | verified (F1) | PDF, DOCX, XLSX, PPTX in a confined step; PNG scans by the vision model (device-verified) |
| request_access | implemented (F1) | a pending row (migration 0024); the owner decides with `pelctl` |
| get_access_status | implemented (F1) | the caller's own requests |
| get_my_permissions | implemented (F1) | resolved identity, grant expiry and tools |
| verify_receipt | implemented (F1) | own receipts only; optional response digest check |
| get_disclosure_status | implemented (F1) | floor, per-grant budget and use, yes/no limit (own grant only) |
| preview_execution | implemented (F1) | the same checks as a call, nothing runs |
| validate_workflow | implemented (F1) | inputs, step permissions, model readiness, approval state |
| get_system_status | implemented (F1) | the caller's tools only, bucketed, with the emergency stop |

### F2: TensorRT-LLM (section 5)

| Requirement | Class | Gap |
|---|---|---|
| TensorRT-LLM backend | implemented (F2) | 1.3.0rc13 serving Qwen3-8B FP8, device-verified; Qwen4 and Qwen3.6 unsupported in this release (measured) |
| Common inference backend interface | implemented (F2) | `llm.structured` and `llm.chat` on one OpenAI-compatible client; Ollama reports the same timings |
| Backend selection by task, compatibility, latency, resources | implemented (F2) | `generate_text` `preference`: ready before cold, then estimated time from measurements; unavailable (e.g. no memory) skipped |
| list_inference_backends, compare_inference_backends, benchmark_model, evaluate_model | implemented (F2) | the first two for everyone with text tools; the suites for developers, fixed synthetic prompts, numbers only |

### W1–W6: Private AI Workspace (sections 6, 10–13)

| Requirement | Class | Existing base |
|---|---|---|
| W1 Keycloak sign-in, secure browser sessions, tailnet access | implemented (W1) | own client `pel-workspace` with `HostSignIn`; `/workspace` on `tailscale serve` (owner approved 2026-12-24), checked from the Spark through the tailnet name; device enrolment stays in scripts (owner decision) |
| W1 navigation, connection status, capability and model discovery, preferences, roles, device and session management | implemented (W1) | `/workspace` (ADR-0035): sections by the person's tools, status polling, tools by catalog group, models and backends, preferences, own sessions |
| W2 conversations, history, projects, context, memory, renderers, progress, receipts, previews | implemented (W2) | ADR-0036: each message is one gateway call (`ask` or `generate_text`) under the person's context; answers are job references fetched again through the gateway; bounded context; opt-in notes (`workspace_memory`); own Markdown renderer; cancel, retry, preview, receipt check. Auto mode is single-turn |
| W3 uploads, binary documents, OCR, collections, cited answers, comparisons, graphs, images, video, retention, downloads | implemented (W3, ADR-0037, ADR-0038) | Knowledge screen: uploads, labels, indexing, analysis, cited answers from documents or graphs, graph view, images, video (480p on this Spark); downloads in the managed viewer. Document comparison is not a separate tool |
| W4 agents, workflows, schedules, job history, approval and notification centres, coder diff and tests, commits | implemented (W4, ADR-0039), except NOCA | the workspace Automation screen over the existing tools; `list_my_jobs` and `list_my_approvals`; approvals stay the owner's; diffs open in the managed viewer; updates while the page is open. NOCA waits for owner decisions |
| W5 mobile, PWA, camera and microphone, live vision, mobile approvals | done except the microphone (ADR-0044) | Live screen (start, change, stop) with time left and an indicator on every screen; camera only in the viewer, released when the page is hidden; phone layout (four sections and More); job monitoring across devices; content-free notifications on an open page; install button; responsive viewers. Approvals stay off the phone (owner, 2026-12-27). **Blocked:** the microphone (A1 speech models: a download and GPU, after the cooling check). Not verified on a real phone (R1) |
| W6 validation across devices, users, sessions, failures | done on the Spark (2026-12-27), except real devices | `docs/W6_WORKSPACE_VALIDATION.md`: users, browsers, expiry, revocation, dropped connections, concurrent jobs, limits, malicious input, tool-by-tool parity with MCP; eight defects fixed with regression tests. Chromium only; real Mac and phone browsers are R1 |
| Workspace backend (conversation, context, intent and model routers, sessions, events, projects, approvals, notifications, preferences) | implemented (W1–W4) | conversation, context, project and memory managers (W2); sessions and preferences (W1); the tool relay (W3); job history, approvals and page-side updates (W4); all on the gateway's one call path |
| Private application API (section 13) | planned (ADR-0045) | MCP, console and viewer APIs today; AP1–AP4 build `/api/v1` on the gateway's one call path |

### Knowledge graph and GraphRAG (section 7)

| Requirement | Class | Gap |
|---|---|---|
| Triples, entities, normalisation, graph store, provenance, labels, traversal, QA, hybrid retrieval, invalidation, contradictions, viewer, export | implemented (W3, ADR-0037), except contradictions and export | PostgreSQL tables (owner decision); triples by Qwen4 kept only when grounded in their chunk; provenance per relation; the document's ACL and label; one- and two-hop traversal; GraphRAG combines graph facts with Qdrant excerpts and withholds untraceable answers; a rebuild or deletion invalidates; SVG view in the workspace. Contradiction detection and export are not built |
| Graph database choice (Neo4j vs ArangoDB) | decided (owner, 2026-12-24) | PostgreSQL tables, no graph database (ADR-0037) |
| GraphRAG retrieval selection and PEL-Bench evaluation | partial | `answer_from_graph` combines graph facts and Qdrant excerpts, device-verified; no PEL-Bench scoring of graph answers yet |

### NOCA computer automation (section 9)

| Requirement | Class | Gap |
|---|---|---|
| NOCA adapter behind OpenShell, isolated target environment, capabilities, approvals, screenshots policy, workspace view | missing | NOCA was read, not installed (E5a). Whether a target VM or desktop can run on the GB10 is unknown: first step is the compatibility check; if blocked, the owner is asked for a target architecture |

### A1: speech, voice, video and advanced capabilities (sections 14, 15)

| Requirement | Class | Gap |
|---|---|---|
| transcribe_audio, generate_audio, voice sessions | missing | no audio models; the `audio` pool name exists |
| analyze_video, generate_video, generate_video_from_image, list_video_workflows, estimate_video_resources, process_video | partial | `generate_video`, `generate_video_from_image`, `list_video_workflows` built and device-verified at 480p (ADR-0038; estimates through `estimate_job_resources`); `analyze_video` and `process_video` not built; 720p off until the Spark's cooling is fixed |
| generate_structured_output | partial | the planner uses closed structured output internally; no tool |
| invoke_private_api | missing | needs the egress allowlist or a registered internal API, reviewed |
| evaluate_model, benchmark_model | partial | PEL-Bench and baselines (operator tools) |

### D1: developer ecosystem (section 16)

| Requirement | Class | Gap |
|---|---|---|
| Adapter SDK (manifest, schemas, lifecycle, health, resources, permissions, labels, secrets, cancel, templates, docs) | implemented (D1, ADR-0040) | `pel_core.sdk`; manifests declare data handling, settings and secrets; scaffold `tools/new_adapter.py`; `docs/ADAPTER_SDK.md` |
| OpenAPI importer | implemented (D1, ADR-0042) | `tools/import_openapi.py`: local apps on 127.0.0.1 only, from a file, closed schemas, every operation disabled; loose operations kept with a reason |
| MCP server bridge | implemented (D1, ADR-0043), with a synthetic server only | reviewed file per server, allowlisted tools under MCP-PEL's names, descriptions and closed schemas, pinned definitions, one confined step per call with no network, Cedar, audit and incidents; real servers wait for the owner's approval of each download |
| Policy simulator | implemented | console policy playground |
| Privacy disclosure preview | implemented (D1, ADR-0041) | `preview_execution` 0.2.0 adds `disclosure`: result fields, output label, destinations and whether the ledger records it, from the tool's declaration only (never the data, no ledger cost) |
| Policy-scoped execution cache | implemented (D1, ADR-0041) | same person, grant, roles, purpose, policy, models and tenant data; reviewed `reuse_seconds` per capability; every reused result still leaves only through `get_job_result` |
| Adapter certification tests | implemented (D1, ADR-0040) | `make certify`: static checks on every manifest (in `make docs`); dynamic lifecycle, refusal and cancellation checks |
| Reproducible PEL-Bench | implemented | `pel_core.bench`, scenario files, reports |

### Deferred by the owner (section 19)

Training and fine-tuning, standalone quantization pipelines, Isaac Sim and robotics, multi-Spark
federation. Using existing pre-quantized models for inference is allowed.

## 3. Phases (dependency order), reconciled with existing names

Existing phases P0–P9, E1–E7, the final stabilization and the final remediation are complete or
closing (Stage 1). The new identifiers continue them; none restarts a completed phase.

| Phase | Builds on | Content | Needs from the owner |
|---|---|---|---|
| **F1** foundation and essential APIs | P9, E1, E7, ADR-0029, ADR-0032 | emergency stop; binary document ingestion (PDF, DOCX, spreadsheets; OCR later); lineage view; the twelve essential capabilities on the one authorization path | approval of any parsing library (Python packages) and an OCR model download |
| **F2** TensorRT-LLM | P4 adapters, lifecycle, PEL-Bench | the playbook, a GB10-compatible image and one officially supported model; a common inference backend interface; measured comparison with vLLM and Ollama; backend selection from measurements | the image and model download (size named first) |
| **W1** workspace foundation | P8 viewer sign-in, tailnet | a separate workspace app (React, TypeScript, Vite; Tailwind and PWA tooling need npm approval), sign-in, sessions, navigation, discovery, preferences | npm packages (Tailwind, PWA plugin) |
| **W2** conversations (done, ADR-0036) | `ask`, jobs, receipts | conversation, context and project managers on the gateway; validated content only | — |
| **W3** knowledge and creative (done, ADR-0037, ADR-0038) | Qdrant, artifacts, ComfyUI | binary uploads, collections, cited answers, **knowledge graph and GraphRAG** (PostgreSQL, owner decision), **video generation** (Wan 2.2 TI2V 5B, owner decision) | — |
| **W4** agents and NOCA | agents, coder, workflows, approvals | workspace screens for agents, workflows, schedules, approvals, notifications, coder diffs; **NOCA** adapter and an isolated target | NOCA components; the target environment (VM or separate machine) |
| **W5** mobile and live (done except the microphone, ADR-0044) | live vision, viewer | PWA, microphone and camera sessions with lifetimes and indicators; approvals shown on the phone, decided only by the owner (owner, 2026-12-27) | a phone for testing; the microphone waits for A1 |
| **W6** workspace validation (done on the Spark, 2026-12-27) | browser tests | devices, users, sessions, failures, same policies as MCP | real devices in R1 |
| **A1** speech, voice, video | lifecycle, pools, ComfyUI | speech models (transcription, synthesis), voice sessions, **video generation** (one model chosen from measurements), video analysis, structured output | model downloads (each named with its size and licence) |
| **D1** developer ecosystem | adapter contract | SDK packaging, OpenAPI importer, MCP bridge, disclosure preview, execution cache, certification | — |
| **R1** final release validation | all | every suite on one revision in Docker and K3s, Mac and mobile, reports and deliverables | the Mac and phone checks; push authorization |

Mandatory and never silently deferred: TensorRT-LLM (F2), NOCA (W4), knowledge graphs and
GraphRAG (W3), video generation (A1). If hardware or upstream blocks one, it is recorded here as
**blocked** with the evidence, alternatives and a proposed resolution, and the owner is asked.

## 4. Progress

| Phase | State |
|---|---|
| Stage 1 (ADR-0032) | validated on `276ae08` except the Mac check, which the owner runs later; the `v0.3.0` tag waits for it (extended report section 14) |
| F1 | **built and tested** on branch `stage2-f1` (ADR-0033); device-verified: scans, PDFs, embeddings. Still open in F1: the K3s reboot check (owner), JPEG scans and scanned PDFs (moved to W3) |
| F2 | **built and device-verified** on branch `stage2-f1` (ADR-0034): TensorRT-LLM, the common text operation, measured selection, four tools. Measured: not faster than vLLM on the same model except first token and memory |
| W1 | **built and tested** on branch `stage2-f1` (ADR-0035): services 9, browser 6, unit 13; the tailnet path waits for the owner |
| W2 | **built and tested** (ADR-0036) |
| W3 | **built**; graph device-verified, video at 480p device-verified (ADR-0037, ADR-0038); 720p and image-to-video wait for the cooling check |
| W4 | **built and tested** except NOCA (ADR-0039); NOCA waits for owner decisions |
| W5 | **built and tested** except the microphone (ADR-0044); the microphone waits for A1 |
| W6 | **validated on the Spark** (2026-12-27, `docs/W6_WORKSPACE_VALIDATION.md`): eight defects fixed with regression tests; real Mac and phone browsers are R1 |
| A1 | not started: speech models need downloads and the GPU (cooling check) |
| D1 | **built and tested** (ADR-0040 to ADR-0043) except third-party MCP servers (each needs the owner's approval) |
| Private application API (section 13) | **planned** (ADR-0045, owner decisions 2026-12-27): a person signs in through each owner-registered app (OAuth with PKCE); Spark first; file details only; scopes per tool group. AP1 (registry, `pelctl` app commands, `pel-api` tokens, scope ceiling at discovery and call) and AP2 (`/api/v1` for tools, files, jobs, models, graphs, video, approvals, access; `PEL_ENABLE_APP_API`, loopback only) and AP3 (conversations shared with the workspace, content-free events and notifications, devices) **built and tested**; AP4 (documentation and a sample client) next; computer automation and voice wait for NOCA and A1 |
| R1 | not started: needs the Mac and phone checks and push authorization |
