# MCP-PEL — repository engineering instructions

Read **docs/IMPLEMENTATION_BLUEPRINT.md** in full before implementing or planning a new milestone. This is the canonical product specification. MCP-PEL is the Model Context Protocol – Private Execution Layer, a standard-MCP-compatible policy-governed private compute and multi-application orchestration layer on DGX Spark, accessed from an enrolled Mac or other approved host.

## Working method

- Inspect the actual repository, existing architecture, test results, hardware profile and pinned upstream API/SDK versions. Treat proposed choices in the blueprint as ADR candidates, not already implemented behavior.
- Implement one reviewable vertical slice at a time. Start with synthetic data, a mock adapter and a private aggregate capability. Follow the roadmap, but do not defer fundamental security until the security-hardening phase.
- Before coding, write a short plan, acceptance criteria, risks, and proposed files. After coding, run actual lint, typing and tests; report real commands/results, failures, unresolved assumptions and next step. Update docs/status matrix. Never claim hardware support from mocks or a vendor playbook alone.
- Use typed Python (FastAPI, Pydantic, official pinned MCP SDK), explicit schemas, narrow interfaces, dependency injection, ADRs, durable PostgreSQL jobs and isolated runtime adapters as proposed. React/TypeScript for admin/operator console after backend safety works. Prefer modular monolith over premature microservices.
- Work with small commits. Do not silently change the security model. If a contract is ambiguous, resolve it in ADRs and ask for decisions affecting confidentiality, authorization or privileged effects.

## Mandatory security invariants

1. Default deny. Independently verify human/user, tenant, role, agent delegation, workload, device, host, purpose, time, scope, resource, operation, destination and approval. Never trust the prompt, model-generated plan, caller-supplied roles or a worker's claim as authority.
2. Enforce authorization at tool discovery, direct tool call, each DAG node/edge, effect, retry, release, artifact read and applicable cancellation. Child grants intersect parent grants. Revocation and expiry apply to in-flight work and releases.
3. Keep private data, raw prompts, intermediate values, embeddings, model artifacts and unapproved output behind the Spark boundary. No external model fallback in strict-local mode. A generic MCP host may transmit tool results to its LLM; use explicit approved output schemas and a separately authenticated managed viewer for private human-only artifacts.
4. Validate all ingress and egress deterministically where possible; protect against prompt injection, path traversal, arbitrary SQL/commands, SSRF, poisoned manifests, receiver confusion, side channels and repeated disclosure. Do not treat redaction or a risk score alone as a guarantee. Apply labels, lineage, bounded query families, cumulative release ledger and atomic check/release.
5. Only execute registered typed capabilities via pinned, approved adapters/profiles. Never expose unrestricted shell, Docker socket, filesystem, model runtime API, raw SQL, arbitrary graphs, code or install commands. No worker may bypass ingress/egress gates. Separate admin and data authority.
6. Use approved TLS/authentication for MCP transport, short-lived audience-bound credentials, scoped downstream workload credentials, secret mounts and protected key storage. No token forwarding to unrelated services, no plaintext private payloads in logs, no secrets in Git. Signed receipts attest recorded decisions and digests, not absence of leaks.
7. Do not run unreviewed privileged installs, destructive commands, arbitrary remote scripts, firewall/network changes, mass downloads or disruptive model/start/stop actions without explicit operator approval. Do not alter existing DGX Spark/EchoMind workloads. Use isolated synthetic fixtures; no employer/customer confidential data or code without permission.
8. Schedule measured unified-memory, GPU/CPU/disk/time budgets; preserve job isolation. Enforce cancellation, idempotency, timeout, recovery, bounded replan and cleanup. Fail closed or request narrow approval rather than weakening policy.

## Milestones

- P0: repo + decisions + schemas + fixtures + CI.
- P1: Mac MCP client/bridge → Spark gateway → safe synthetic aggregate, allow and deny.
- P2: real trusted identity, scoped policy, release contracts, ledger, receipts and negative tests.
- P3: registry, mock lifecycle, durable jobs, private artifact store and authorized cancellation.
- P4: approved Ollama and vLLM adapters, real hardware smoke tests; later TensorRT-LLM.
- P5: approved ComfyUI template, local VLM, local RAG/graph and managed artifacts.
- P6: bounded multi-adaptive DAG, PCAD, scheduling and comparable benchmarks.
- P7: training/quantization and isolated agent workers, expanded catalog.
- P8: operator UI, approvals, policy playground and authorized managed viewer.
- P9: security tests, actual Spark verification, installation docs, open-source release and limitations.

All 29 NVIDIA catalog workflows and all 74 broader playbook entries live in the blueprint. They are inventory candidates, not installed apps. Label each adapter proposed, mock-tested, device-verified, unsupported, or deferred. Confirm ARM64/GB10/CUDA support, license, pinned version, available memory, actual app API, health, resource profile, network, tests and release policy before enabling it.

## Initial task

Read the blueprint; propose the first milestone plan, file tree, acceptance tests and ADRs. Implement the P0/P1 synthetic vertical slice only after planning. Prove an authorized aggregate returns a minimal result and unauthorized raw records/direct calls do not. Stop and report findings before enabling real private data or broadly provisioning apps.

## Reference-driven, playbook-first workflow (added by the owner, 2026-12-20)

This adds to everything above and overrides none of it. NVIDIA playbooks and upstream examples are implementation references, never authority to weaken a security invariant, skip an approval gate, run a privileged script, expose a service or disrupt an existing workload.

**Official references.** Use throughout development, together with the official docs and repositories of every framework, model, application and library being integrated:
https://build.nvidia.com/spark · https://github.com/NVIDIA/dgx-spark-playbooks · https://docs.nvidia.com/dgx/dgx-spark/ · https://docs.nvidia.com/dgx/dgx-spark-porting-guide/latest/ · https://github.com/NVIDIA/NOCA · https://docs.nvidia.com/noca/ · https://github.com/NVIDIA/OpenShell (now redirects to `ai-openshell/openshell`).

**Project memory. Consult these before relevant work, and update them after each significant task:**
- `docs/references/NVIDIA_PLAYBOOK_INDEX.md`: every playbook at a pinned commit, what it maps to, and whether it has been read.
- `docs/references/APPLICATION_INTEGRATION_GUIDE.md`: the playbook-first checklist, the standard adapter contract and the per-application record template.
- `docs/references/HARDWARE_COMPATIBILITY.md`: measured facts about this Spark and the ARM64 status of every component.
- `docs/references/KNOWN_ISSUES.md`: problems found, with their workaround or status.
- `docs/IMPLEMENTATION_STATUS.md`: what is done, what is in progress, and the next unfinished task.
- `docs/DEVELOPMENT_LEARNINGS.md`: short, actionable lessons, so research is not repeated.
- `docs/STATUS.md`: verification evidence (commands and results) and adapter labels.
- `docs/BENCHMARKS.md`: measured results from this Spark (baselines, planner, end-to-end timings); update it when a change could move a number.
- `docs/AUDIT_2026-12-21.md`: the end-to-end code audit: fixed defects with their regression tests, and deferred findings with their target phase. Check the deferred list before working in an area it names.

Store concise, actionable knowledge there instead of re-fetching and re-reading the same sources.

**Playbook-first.** Before implementing any application adapter, model integration, infrastructure component or NVIDIA-specific feature:
1. identify the relevant official playbook;
2. read its complete applicable setup procedure;
3. review prerequisites and hardware requirements;
4. review installation, configuration, startup, execution and shutdown;
5. examine official example code, scripts, containers and API docs;
6. identify existing solutions to reuse or adapt;
7. review troubleshooting and known limitations;
8. identify verification procedures and expected results;
9. check licensing and version compatibility;
10. adapt the supported implementation to the MCP-PEL architecture.

Do not reinvent what reliable official libraries, APIs, SDKs or implementations already provide. Do not copy playbook code blindly: understand it, reuse the right parts, and compare alternatives on compatibility, performance, security, reliability and integration effort.

**Hardware-aware.** The target is DGX Spark: aarch64, GB10, DGX OS, its CUDA and driver, unified memory. Inspect the real environment before installing or configuring anything (architecture, GPU, OS, CUDA, driver, free memory, container runtime, installed apps and models, disk, running services). Never assume x86 artifacts work on ARM64. Do not reinstall or replace working dependencies unnecessarily, and do not disrupt existing workloads.

**Universal application integration.** Every supported application gets a reusable, standardized integration using the manifest and adapter contract of blueprint section 12. It covers discovery, installation-status detection, compatibility validation, dependency checks, configuration, an approved installation procedure, startup, model loading, API and capability discovery, health, task execution, progress, errors, resource monitoring, cancellation, shutdown, recovery, output validation and policy enforcement. Prefer documented native APIs over GUI automation. Use NOCA only where desktop, browser or terminal interaction is genuinely necessary, and OpenShell where isolated agent execution fits. Every such use runs behind the gateway's authorization, sandboxing and egress controls.

**Per-reference knowledge to record:** name and purpose, official URL, repository and pinned revision, supported hardware, dependencies, configuration, installation, API endpoints, startup and shutdown, health checks, example requests and responses, resource needs, known compatibility issues, security considerations, integration status, test results and lessons learned.

**Engineering priorities:** modular reusable code, proven frameworks, hardware-optimized implementations, minimal dependencies, asynchronous execution, efficient resource use, standard APIs, graceful failure and recovery, extensibility, maintainability and reproducibility.

**Never bypass:** authentication and authorization; role- and time-based permissions; resource-level access control; ingress and egress policy; the private execution boundary; application sandboxing; policy-constrained adaptive workflows; compute scheduling; output validation; selective disclosure; audit and provenance.

**Loop for every task:** inspect the existing implementation → consult the references → identify reusable solutions → plan → implement → test → verify → document → update project memory → continue. After each significant task, record what was built, which references were used, the actual test results, compatibility issues and fixes, and progress, and name the next unfinished task. Always distinguish proposed, mock-tested and DGX Spark hardware-verified functionality. Never report untested functionality as working. Do not restart completed phases or refactor stable components without a specific reason.

## Planning-model decisions (owner, 2026-12-20)

- **Preferred candidate** for the primary intelligence and orchestration model: Qwen4-35B-A3B (references: https://huggingface.co/Qwen/Qwen4-35B-A3B, https://huggingface.co/Qwen/Qwen4-35B-A3B-FP8, https://huggingface.co/nvidia/Qwen4-35B-A3B-NVFP4, https://recipes.vllm.ai/Qwen/Qwen4-35B-A3B). **Fallback and comparison baseline:** Qwen3.6-35B-A3B. Both are *proposed* until PEL-Bench runs pass on this Spark.
- Evaluate FP8 and NVFP4 on the real GB10 (CUDA, driver, ARM64 builds, installed engines, free unified memory) **before** any download. Model downloads and starting vLLM or any model server need operator approval.
- The model sits behind a **model-agnostic inference interface**, so it can be swapped or upgraded without redesign. Its jobs: intent classification, semantic capability selection, structured workflow generation, task decomposition, adaptive replanning and result interpretation.
- **The model is never the authorization, privacy, security or disclosure authority.** Those stay with deterministic policy (Cedar), validated contracts and the independent release guard and ledger. Model output is untrusted input to the planner validator.
- Evaluate IBM ContextForge, LangGraph, Open Policy Agent, NVIDIA OpenShell, NVIDIA NOCA, vLLM and MCPMark, and reuse what fits the architecture rather than rebuilding it.
- Record research, references, compatibility findings, benchmark results and decisions in `docs/references/MODEL_SELECTION.md`. **PEL-Bench** compares candidate models on representative MCP-PEL workflows, security tests, latency, memory and task completion.
- Never label a model or integration hardware-verified until real tests have passed.
- **Decision (owner, 2026-12-20, after steps A and B):** use **Qwen4-35B-A3B-FP8** as the planning model (vLLM nightly, text-only, `reasoning_effort` set per task, reviewed profile `deploy/model-profiles/qwen4-35b-a3b-fp8.sh`). Qwen3.6-35B-A3B-FP8 is the fallback. Its verification covers PEL-Bench only until the planner is wired into the gateway and tested end to end.

## P7 decisions (owner, 2026-12-21)

- **Agent workers use NVIDIA OpenShell v0.1.12**, pinned binaries (never the `curl | sh` installer), gateway as a user service on 127.0.0.1 with mTLS. v0.1.13 is unusable until upstream publishes its Docker driver again (ai-openshell/openshell#6705). Design and limits: ADR-0017; setup: `tools/openshell_setup.py`, `make openshell-verify`.
- **Training (Unsloth) and quantization (Model Optimizer) were skipped by the owner.** txt2kg was deferred here, then made mandatory by the owner on 2026-12-24 (Stage 2, `docs/PRODUCT_ROADMAP.md`).
- Every MCP-PEL container gets a dead resolver (`--dns 127.0.0.1`): masquerade off alone still let DNS out.

## P8 decisions (owner, 2026-12-21)

- The console and viewer UI uses the owner-approved npm packages (React 19.3, Vite 8.4, TypeScript 7.1, Playwright Test 1.66), pinned in `console/package-lock.json` and installed with `--ignore-scripts`. Ask before adding any other npm package (for example `@types/node`) or downloading a browser.
- Admin authority (operator console, separate process, `pel_console` role) and data authority (gateway, viewer) stay apart; the policy loader enforces it. Design: ADR-0018.

## P9 notes (2026-12-21)

- Release gates and their evidence: `docs/RELEASE_GATES.md`; security tests by family: `docs/SECURITY_TESTS.md`. Update both when adding a control or test.
- `tools/backup.py backup|drill` (AES-256-GCM, owner-only key) and `tools/sbom.py --check` belong in any release checklist. Failure drills: `tests/services/test_p9_drills.py` (device, opt-in; they restart MCP-PEL's own services only).
- Every HTTP app is wrapped in `pel_core.web.failclosed.FailClosed`: an unhandled error is a fixed 503 and logs its type only. Keep new apps behind it.

## Stabilization notes (2026-12-21)

- The owner asked to finish and stabilize the original MVP before any extended requirement
  (Kubernetes, extended orchestration, real-time vision, more NVIDIA integrations): those stay
  on the future roadmap until the owner approves them after `docs/MVP_ACCEPTANCE_REPORT.md`.
- Tracked work: `docs/MVP_REMEDIATION_PLAN.md` (R01–R36). Every fix has a regression test that
  fails on the old code; keep that rule.
- Writes need their own effect permit (`policies/private_writes_v1.toml`, ADR-0019). A new write
  tool must be added there; `tests/services/test_stabilization_writes.py` fails otherwise.
- Every tool result is validated against its declared output schema before it leaves
  (`GatewayService._check_output`). Change a result shape and its schema together.
- Generated documents: `docs/TOOL_REFERENCE.md` (`tools/tool_reference.py`), SBOM and licences
  (`tools/sbom.py`). `make docs` checks both; regenerate after changing tools, policies,
  workflows, agent profiles, profiles or locks.
- `make typecheck` covers `src/` and `tests/` (not `tools/`); run plain `uv run mypy`, not `mypy src`.
- Grants are issued by the owner with `pelctl issue-grant` only (owner decision); the console
  can revoke grants and devices but never issue them.
- The yes/no cap counts per tenant (owner decision R36).

## Extended product requirements (owner, 2026-12-21) — gated

- Saved unchanged in `docs/EXTENDED_REQUIREMENTS.md`; evaluated, de-duplicated and phased
  (E1–E7) in `docs/EXTENDED_ROADMAP.md`. Everything there is **proposed**.
- **Do not implement any of it** until: the MVP acceptance report is complete, the GPU tests pass,
  Mac-to-Spark connectivity is verified with a real MCP host, and the owner explicitly approves
  the stable MVP baseline. Preserve all existing functionality, security guarantees and tests.
- **Gate passed** (owner, 2026-12-21): `v0.1.0` tagged after the Mac test; extended work proceeds
  phase by phase. E1 is done (ADR-0020): `pel_core.system` measures or says "unavailable";
  operator views, alerts and loopback `/metrics` live in the console only; operator commands
  (unload, clean-up) are recorded by the console and carried out by the gateway, never directly.
  Artifact quotas return `QUOTA_EXCEEDED`.
- E2 is done (ADR-0021): job pools and priorities come only from `pools/worker_pools_v1.toml`
  (every job capability must be mapped, or the gateway refuses to start); never let a caller
  choose them. A new job capability goes in `JOB_CAPABILITIES` and the pool file together.
  Long handlers may call `pel_core.jobs.worker.save_checkpoint()`.
- E3 (ADR-0022): agent computation runs in OpenShell (default) or MCP-PEL's confined backend
  (`PEL_AGENT_SANDBOX`); both must pass `tests/sandbox_boundary.py`. Never add a network
  allowlist before the E5b egress ADR. The coder profile and switching the default are the
  owner's decisions.
- E3 coder (ADR-0023, owner approved 2026-12-22): `coder_v1` works on MCP-PEL's own copy of an
  owner-registered repository (`~/.config/mcp-pel/coding_repositories.toml`, role `developer` via
  `pelctl add-role`); only tests execute, in the agent sandbox; a change applies only after an
  approval bound to its exact diff, as a new local branch `pel-coder/<change>` (Git plumbing, no
  hooks, never a remote command, working tree untouched). No pushes, installs, host shell or
  credentials, ever. Workspace tools never mix with data tools in a profile.
- E4 live vision (ADR-0024): `vision_session` jobs in the vision pool; frames only from the
  person's signed-in managed viewer, held in memory (newest wins), never stored or logged;
  observations released like `analyze_image`; owner re-checked every 5 s. `/viewer` is served
  on the tailnet (owner approved 2026-12-22) with its own sign-in (`HostSignIn`); the console
  never is.
- E5a (ADR-0025): schedules are rows that run ordinary jobs through `GatewayService.call` under
  the live grant they were made with (ending with it); `.pptx` decks are checked as zips on upload
  and parsed only in the confined sandbox (`extract_presentation`); `review_presentation_v1` is a
  plain template. NemoClaw, OpenClaw and Hermes were read, not installed.
- E7 (ADR-0026): `pel_core.forecast` is measured, rounded and advisory (app outlook, pool load by
  admission's own rule, job history, GPU temperature); `estimate_job_resources` for callers;
  workflows take reviewed fallbacks when a model cannot run. It never admits anything.
- E5b decisions (owner, 2026-12-22, ADR-0027): build the news digest, Telegram notifications to
  the owner's own chat only, and calendar coordination read-only via the private ICS link; news
  only from the five approved RSS feeds; self-only pre-approval (messages to the owner from a
  schedule approved once; any other effect needs an exact-content approval). All egress through
  one allowlisted, audited `pel_core.egress`; only L0/L1 text ever leaves; the bot token and ICS
  link stay owner-only and are never asked for in chat. Built 2026-12-22: `PEL_ENABLE_EGRESS`
  (off by default); a new destination is a reviewed change to `egress/destinations_v1.toml`;
  `send_agent_notification` is the only allowed external effect (`EXTERNAL_EFFECTS`).
- E6 (ADR-0028, owner approved 2026-12-22): `PEL_ORCHESTRATOR=standalone|k3s` (default
  standalone). The owner installs K3s with `sudo deploy/k3s/install.sh` (pinned, offline, not at
  boot); `make k3s-verify` checks it without sudo. Every pod must pass the admission policy
  `mcp-pel-pods`; a new K3s app profile is a reviewed change with its image imported by the owner
  (only `mcp-pel.local/` images exist). MCP-PEL uses the narrow `apps`/`observer` kubeconfigs,
  never the admin one. Job workers stay gateway threads in both modes; scale, drain and restart
  are console requests the gateway carries out between jobs (`pel_core.orchestration`).
- Final stabilization decisions (owner, 2026-12-22): Prometheus v3.13.7 and Grafana 13.3.4
  approved (pinned ARM64 images, loopback only, scraping only the console's `/metrics`); job
  execution: the owner first chose one confined worker process, then (after live-vision frames
  and the single lifecycle controller showed it needs two new IPC channels) **a confined process
  per job step**: each model, document or image step runs in its own short-lived executor
  (Landlock files and connect-only to its one model port, seccomp, per-job cgroup CPU, memory and
  process caps, no database); the gateway keeps sign-in, policy, scheduling, model start/stop and
  release; the reboot check happens when the owner reboots at a time that suits EchoMind; Trivy's
  database refresh and an OSV query are approved for the final scans. **Do not push or publish a
  release without the owner's authorization** (local commits and a local tag only).
- HR managed view (owner, 2026-12-23): build it **viewer-only** for `hr_admin` (blueprint §6.2,
  demo step 1): individual synthetic HR records in the managed viewer, never over MCP or to any
  model, under a time-limited grant the owner issues with `pelctl`, every record view audited.
- Final stabilization notes (2026-12-23):
  - severe violations go through `pel_core.incidents` (codes only; the worker quarantines the
    job); add a new kind there, never a second alert path;
  - `pel_core.catalog` is the one list of tool groups (tool reference, console catalog,
    annotation test, open-world hints); add a new tool group there;
  - `ask` gets unavailable tools from the lifecycle forecast; `settle_unavailable` is shared by
    the planner and PEL-Bench; ask's result intents come from `ASK_INTENTS` only;
  - `run_confined` starts only `CONFINED_MODULES`; each database role keeps one purpose (add a
    role rather than widen one);
  - `make test` also runs the static checks in `tests/security`: run it, not only the unit folder.
- Final remediation (owner, 2026-12-23, ADR-0032):
  - a stored result leaves only under the live grant it was made under and while every tool in it
    is still permitted (`GatewayService.permits`); notifications ask Cedar when they send;
  - a revocation is final except for `pel_migrator` (migration 0023 trigger);
  - each job capability's deadline and whether it may be re-run after a lost worker come from
    `pools/worker_pools_v1.toml` (`deadline_seconds`, `replay_after_worker_loss`); work that
    released, stored or sent anything is never re-run;
  - steps never run without their systemd-scope caps; they die with the gateway, and a gateway
    taking control cleans up leftovers (`pel_core.sandbox.cleanup`);
  - the calendar stays off until the owner configures it;
  - a closing gateway ends its running jobs (`Worker.stopping`); worker ids carry the process id
    and a random tag (`process_worker_id`), so two gateways never share one.

## Stage 2: product completion and Private AI Workspace (owner, 2026-12-24) — gated

- Requirements saved unchanged: `docs/PRODUCT_COMPLETION_REQUIREMENTS.md` (all) and
  `docs/WORKSPACE_REQUIREMENTS.md` (workspace sections). Classification, phases (F1, F2, W1–W6,
  A1, D1, R1) and progress: `docs/PRODUCT_ROADMAP.md`; update it after every phase.
- **Order:** Stage 1 (ADR-0032) must pass and be tagged first; only then F1.
- **Mandatory now** (owner): TensorRT-LLM, NVIDIA NOCA, knowledge graphs and GraphRAG (txt2kg as
  the reference; this replaces the earlier P7 deferral), video generation, the workspace, the
  essential capabilities, speech and voice, the adapter SDK, the OpenAPI importer and the MCP
  bridge. Never defer one silently: if blocked, record it as blocked with evidence and ask.
- **Still deferred:** training and fine-tuning, quantization pipelines, Isaac Sim and robotics,
  multi-Spark federation (pre-quantized models for inference are allowed).
- The tool inventory is generated from `pel_core.catalog` (36 tools; the earlier "38" was wrong).
- The workspace and the application API sit on the gateway's one authorization path; no second
  execution or security platform. Each download, npm or Python package and model start is still
  asked for first.
- When work starts: one job lifecycle (extend the durable jobs, no second queue), one
  authorization path (`GatewayService._dispatch`), admin capabilities only in the console API,
  external effects only after an egress-gateway ADR and digest-bound approvals, and telemetry
  either measured or reported as unavailable.
- F1 decisions (owner, 2026-12-24): F1 proceeds on branch `stage2-f1` while the Stage 1 Mac
  check waits (tagged `v0.3.0` on `85fdb02`, the commit the Mac check ran on; owner, 2026-12-30). PDFs are
  read with the system's poppler `pdftotext` inside a confined step (no download); Word and Excel
  with the standard library inside the confined sandbox, like PowerPoint; scanned pages with the
  local vision model (results labelled model-read). Design: ADR-0033.
- F1 as built (2026-12-24, ADR-0033): self-service tools answer about the caller only (someone
  else's receipt, request or model looks like none); previews never call a handler or request an
  approval; access requests are rows only `pelctl` decides; the emergency stop is one database
  flag only `pel_migrator` lifts (`pelctl resume`), checked in the job claim and scheduler SQL;
  `pel_core.sandbox.document_extract` is the only confined step that may execute a program
  (`pdftotext`, for a PDF); lineage edges are written in the job's success transaction. A new
  job capability goes in the eight places listed in `docs/DEVELOPMENT_LEARNINGS.md`.
- F2 as built (2026-12-24, ADR-0034): TensorRT-LLM 1.3.0rc13 serves `nvidia/Qwen3-8B-FP8` (owner
  approved both downloads) through `pel_core.adapters.trtllm`, Docker only, thinking always off;
  `generate_text`'s `preference` is `quality` (always Qwen4 on Ollama) or `speed` (chosen from
  `deploy/inference/backend_measurements.json`, written only by `tools/measure_backends.py`);
  a caller never names a backend for it. A new text backend is a reviewed change in the places
  listed in ADR-0034's consequences.
- W1 decision (owner, 2026-12-24): the workspace uses `tailwindcss` and `@tailwindcss/vite`
  4.3.5 (MIT, pinned in `console/package-lock.json`, installed with `--ignore-scripts`); its PWA
  is MCP-PEL's own manifest and service worker, no PWA plugin (no Workbox).
- W2 as built (2026-12-24, ADR-0036): a workspace message is one `GatewayService.call` under the
  person's context (auto → `ask`, text → `generate_text` with bounded context); the workspace
  stores the person's own words and a job reference, never answer content, and fetches each
  answer again through `get_job_result` (so revocation withdraws it); notes are the person's
  own, opt-in, Cedar `workspace_memory`, never for the planner; answers render without HTML,
  images or followed links. Every SQL statement there is a fixed literal matching tenant and user.
- W3 as built (2026-12-24, ADR-0037; owner chose PostgreSQL tables for the graph): a graph
  belongs to an indexed document, follows its access (`DocumentRegistry.visible` at every query),
  is built only by its owner and is deleted with it; triples are kept only when both names occur
  in their chunk; graph answers are withheld unless citations and numbers trace. The workspace
  reaches tools only through the allowlisted relay `WORKSPACE_TOOLS` (one gateway call each).
  Video generation waits for the owner's model choice (a download).
- W3 video as built (2026-12-24, ADR-0038; owner approved the Wan 2.2 TI2V 5B download): two
  reviewed ComfyUI templates, pinned model files (a changed one fails closed before ComfyUI
  starts), image-to-video only from the caller's own PNG at L2 or below, MP4 checked before it
  is stored, viewed and downloaded only in the managed viewer.
- W4 as built (2026-12-24, ADR-0039): the workspace Automation screen over existing tools through
  the relay; `list_my_jobs` and `list_my_approvals` answer about the caller only, never content;
  approvals are only shown in the workspace, never decided there. NOCA waits for the owner.
- Heat guard (2026-12-26, after three freezes from overheating): GPU pools (`uses_gpu = true` in
  `pools/worker_pools_v1.toml`) claim nothing at 80 °C until below 75 °C, and a running GPU job
  fails as `overheated` at 90 °C (`pel_core.system.heat`, read only). A new GPU pool must set
  `uses_gpu`. No GPU load runs until the owner's cooling check.
- D1 SDK (2026-12-26, ADR-0040): `pel_core.sdk` is the adapter surface; every manifest has a
  `[data]` table (at most L2) and names settings and secrets only; new adapters start with
  `tools/new_adapter.py` (drafts in `adapters/drafts/`, never read by the gateway) and must pass
  `make certify` (part of `make docs`).
- D1 decisions (owner, 2026-12-26): the disclosure preview is policy only (release format,
  fields, labels, destination, whether policy allows it), never looks at data, costs nothing in
  the ledger; the execution cache reuses a result only for the same tenant, person and grant
  with the same data, model and policy versions, and every hit still passes authorization, the
  release guard and the ledger; the OpenAPI importer makes drafts only for apps MCP-PEL runs on
  127.0.0.1, from a spec file (JSON, or YAML with the installed PyYAML), every endpoint disabled
  until reviewed, no network; the MCP bridge is built and tested with a synthetic server written
  here, and each real server is added later as a reviewed file (tools allowlisted, confined, no
  network) after the owner approves its download.
- D1 as built (2026-12-26, ADR-0041): `preview_execution` 0.2.0 adds a declaration-only
  `disclosure`; the execution cache lives in the job store, keyed on person, grant, roles,
  purpose, policy, models and tenant data, per-capability `reuse_seconds` in the pool file (only
  replayable work); a reused job is written finished and still leaves only via `get_job_result`.
- D1 bridge as built (2026-12-26, ADR-0043): reviewed `bridge/servers/<id>.toml` (empty by
  default, `PEL_ENABLE_BRIDGE` off); tools named `bridge_*` with our descriptions and closed
  schemas, downstream definitions pinned by digest; each call one confined step
  (`pel_core.sandbox.bridge_step`, no network); only `pel_core.bridge.servers.*` modules run
  until a downloaded server's runtime is reviewed and its download approved.
- W5 (owner, 2026-12-27, ADR-0044): approvals stay off the phone (shown everywhere, decided only
  with `pelctl` or the console). The workspace's Live screen drives live sessions through the
  relay; frames still come only from the managed viewer, which releases the camera when hidden;
  notifications are raised by an open page only, with the fixed text in `FINISHED_NOTICE` (no
  web push). The microphone waits for A1.
- W6 (2026-12-27, `docs/W6_WORKSPACE_VALIDATION.md`): request bodies in the browser apps are read
  only through `pel_core.web.body.read_limited`; NUL in tool arguments is `INVALID_SCHEMA` at the
  gateway for every channel; every `Starlette(...)` app lists `Middleware(FailClosed)` (static
  check in `tests/unit/test_w6_bodies.py`). Browser tests need `BROWSER_HOST_RULES`.
- Application API decisions (owner, 2026-12-27, ADR-0045): a person signs in through each app the
  owner registers with `pelctl` (OAuth with PKCE, 5-minute audience-bound tokens; no API keys, no
  headless apps yet); built on 127.0.0.1 first, `/api` on the tailnet is a later owner decision;
  file details only, contents only in the managed viewer; scopes per catalog tool group
  (`<group>:read|write`) from the registry, enforced in `GatewayService` at discovery and call.
- AP1 as built (2026-12-27, ADR-0045): a new tool group needs a scope name in
  `pel_core.catalog.SCOPE_GROUPS` (a unit test fails otherwise); `pel_core.scopes` is the one
  ceiling check (discovery, `permits`, `_dispatch`); `pel-app-test` is the synthetic app.
- AP2 as built (2026-12-27, ADR-0045): `/api/v1` (`pel_core.api.app`, `PEL_ENABLE_APP_API`, off by
  default, loopback hosts only); a new resource route goes in `ROUTES` and must map onto a catalog
  tool's declared arguments (`tests/unit/test_ap2_routes.py`).
- AP3 as built (2026-12-27, ADR-0045): app conversations are the workspace's `ChatApi` on the same
  rows behind `conversations:read|write`; `AppChat` never uses the person's notes; events and
  notifications are content-free, read through the person's own list tools.
- AP4 as built (2026-12-27, ADR-0045): API routes live in `pel_core.api.routes` only; after changing a
  route or a tool schema run `tools/api_reference.py` (`make docs` checks it). Sample application:
  `examples/application_client`.
- **Pushing (owner, 2026-12-27):** push the branch `stage2-f1` to GitHub as each part is finished and
  tested, after `make secrets-scan`. Updating `main`, adding a tag and publishing a release still need
  the owner's OK each time.
- ADR-0046 (2026-12-27): a graph relation needs a sentence that states it (`pel_core.evidence`); denied
  relations are never facts; anything that reaches a limit reports `truncated`. ADR-0047: caller
  schemas go through `pel_core.structured.read_schema` only. Both need a GB10 run after the cooling check.
- Clients for MCP-PEL's own applications come from `pel_core.loopback.client` only (no certificates, no
  proxy, no redirect); a confined step cannot use the library's default client everywhere.
- `make test-parallel` runs the whole offline suite in under a minute; three files run alone in it, because
  they look at every process of this user. Services and browser suites share ports and the database: never
  in parallel.
- NOCA step N1 (2026-12-29, ADR-0048): computer automation is built around a **simulated** target only
  (`pel_core.automation`, `PEL_ENABLE_AUTOMATION`, off by default). Targets are reviewed files in
  `automation/targets/`; an action is judged by the *effect* the controller reports, never by the agent's words;
  starting and every consequential action need their own digest-bound approval; only a person starts a session.
  A real controller, and `execute_browser_task` as an external effect, are the owner's decisions (N2, N3).
- ADR-0049 (2026-12-29): JPEG is stored rebuilt (`pel_core.media.jpeg`), never decoded in the gateway; a model sees
  only PNGs drawn in the confined step (`draw_page`); at most 10 textless PDF pages per job, the rest reported as
  `unread_pages`; scanned text is not indexed. A job that can call a model goes in a `uses_gpu` pool.
- Page reading asks the vision model for plain text, never a JSON `format` (Qwen4 returned nonsense with one,
  ADR-0049). Cooling is **not solved** (2026-12-29: two minutes of text took the board to 85 °C): short, watched GPU
  tests only, one at a time, stopping at 85 °C; no video or full device suite until the owner says so.
- NOCA target (owner, 2026-12-30): a **VM on the Spark**. Do not install NOCA v0.0.2: its controllers have an
  unreleased sign-in fix (NOCA pull request 238, `docs/NOCA_PLAN.md`); wait for a release that contains it.
- A running job reports `waiting_for: "model_start"` (`LifecycleManager.waits_for_start`); a new job tool's output
  schema needs `WAITING_SCHEMA`. A new automated-test client goes in `pel_core.forecast.TEST_CLIENTS`.
- A1 speech and voice (2026-12-30, ADR-0050): a library in a confined step on the processor, no server, no GPU
  (`pel_core.speech`, `PEL_ENABLE_SPEECH`, off by default). A voice session only turns sound into words and words into
  sound; words are sent as an ordinary message, so never give the voice path a tool call or an approval. Only
  `console/src/workspace/sound.ts` may open the microphone. sherpa-onnx's wheel contains GPL-3.0 code: keep it in the
  `speech` dependency group. No voice cloning. A processor-only model pool sets `heat_guard`.
- Recorded video (2026-12-31, ADR-0051): video files are opened only in the confined step (`pel_core.sandbox.video_step`);
  times are whole milliseconds; a job request may never hold a decimal number.
- Private applications (2026-12-31, ADR-0052): a real one is a reviewed `private_apis/<id>.toml` for `127.0.0.1` only, named
  by the owner. Any method but GET is a write with its own digest-bound approval, sent at most once. People only.
- The planner's instructions (`pel_core.planner.prompt.SYSTEM`) change only with a run of PEL-Bench on the real model, paused
  between questions so that the board stays cool, with thinking off as in the gateway. `settle_general` keeps questions about the
  organisation, its people or today away from the text model.
- Heat pauses (2026-12-31, ADR-0053): video jobs hold MCP-PEL's own ComfyUI still from `PEL_HEAT_PAUSE_C` (70 °C) through
  `HeatGuard.pacing`; keep `CUDA_LAUNCH_BLOCKING=1` in its profile. It is no safety limit: the heat guard's stop stays.
- ADR-0054 to ADR-0057 (2026-12-31): a collection grants nothing, `DocumentRegistry.visible` decides at every use; `auto`
  retrieval is a fixed rule (`pel_core.retrieval.choose`), never a model; summary and comparison points are kept only by
  `pel_core.jobs.reading.supported`; the coder's test output leaves by label, redaction (`pel_core.coding.testreport`) is extra.
- ADR-0058 (2026-12-31): the planner has two scopes. `MEASURED` (default) is pinned by digest and changes only with a PEL-Bench
  run on the real model. `EXTENDED` (`PEL_PLANNER_EXTENDED`, off) stays off until `bench/scenarios_extended` has passed on
  the real model and the owner agrees. Long work is handed off as the person's own job, never awaited; ids must stand in the request.
- Defects found by the full read of 2026-12-31 and their tests: `docs/REMEDIATION_2026-12-31.md`.
- Final acceptance (owner, 2026-12-31): the scope is frozen at 81 tools, no new features. `docs/FINAL_ACCEPTANCE_CHECKLIST.md` is the one
  list of open work: update its row when something closes, with the evidence. The version is `0.4.0rc1`; a tag, a pre-release and
  the stable release each need the owner's OK, and no GPU row runs before the cooling gate (B0) has passed.
- ADR-0059 (2026-12-31): planner speed switches are names from the closed list in `pel_core.adapters.vllm_switches`, chosen only with
  `PEL_PLANNER_OPTIMIZATIONS` (empty). Never change `qwen4-35b-a3b-fp8.sh` for speed, never patch vLLM's sources, never pass free-form
  arguments. A switch is proposed only after `tools/measure_planner.py` (needs B0) and its `verdict`; the owner decides.
- Always-on gateway (owner, 2027-01-01): `make gateway-install` runs it as the user service `mcp-pel-gateway`, which also starts OpenShell.
  Stop it before the services, browser and device suites, and start it again afterwards. Its switches are in
  `deploy/systemd/mcp-pel-gateway.service`; `tests/unit/test_gateway_unit.py` keeps egress, the application API, automation, private
  applications, the bridge, the extended planner and 720p out of it. Hermes, OpenClaw and NemoClaw are references only, not installed.
- Tools in the chat (owner, 2027-01-01, ADR-0060): mode `assistant` suggests one tool with `generate_structured_output`; the run is a separate
  ordinary gateway call. A suggestion is never a confirmation: only tools that read, or are in the reviewed `RUNS_DIRECTLY`, run without the
  person's click. Every new tool needs a question in `bench/chat_questions.toml`; after changing `INSTRUCTIONS` or tool descriptions run
  `tools/chat_questions.py` on the real model in short, cool batches. Show only measured data in the pages, never example numbers.
- Main model and previews (owner, 2027-01-01, ADR-0061): `PEL_KEEP_TEXT_MODEL_LOADED` keeps Qwen4 loaded through `pel_core.adapters.keep`, which never
  evicts another application. The workspace page shows a person's own PNG, JPEG, MP4 and WAV files (`workspace_preview_v1`), nothing else.
- Streaming (owner, 2027-01-01, ADR-0063): `PEL_STREAM_TEXT_ANSWERS` shows `generate_text` answers in the workspace's chat while they are written, through
  `GatewayService.live_text` only. Never add a tool that reads private data to it; MCP hosts and applications get finished results only.
- VoiceChat (owner, 2027-01-01, ADR-0062): an experiment apart from the product, alone on the GPU, in our own closed container. Their launcher is never
  run. Connecting it to MCP-PEL is a later decision of the owner.
  Tested 2027-01-02: it does not pass (right tool 10 of 20, the delay grows). Do not connect it.
- In a git worktree the confined steps import the *installed* `pel_core`, which is the main folder's. Give the worktree its own `.venv`
  (`cp -al`, then its own `.pth` file and script headers) before trusting a test of a confined step.
