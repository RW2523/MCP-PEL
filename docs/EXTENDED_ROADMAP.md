# Extended roadmap: evaluation and phases (2026-12-21)

The owner's extended requirements are saved unchanged in
[EXTENDED_REQUIREMENTS.md](EXTENDED_REQUIREMENTS.md). This document evaluates them against what
is built, removes overlaps, and orders them into phases E1–E7 with acceptance criteria.

**Status (2026-12-22):** the gate below was passed on 2026-12-21 (`v0.1.0`), and E1–E7 have since
been built phase by phase. Each phase section below gives its own status and evidence; the final
state is in `docs/EXTENDED_ACCEPTANCE_REPORT.md` and `docs/REQUIREMENTS_TRACEABILITY.md`. (This
document was written before any of it was built; the analysis below is kept as written.)

## 0. Gate before any extended work

All four, in this order:

1. `docs/MVP_ACCEPTANCE_REPORT.md` completed (done 2026-12-21).
2. The remaining GPU tests pass (`make spark-smoke`, 27 tests).
3. Mac-to-Spark connectivity verified with a real MCP host (A12 over Tailscale HTTPS; waits on the
   owner's two Tailscale steps).
4. The owner explicitly approves the stable MVP baseline.

The baseline is then tagged locally, and every extended phase must keep its regression suite
green: `make check-all`, `make spark-smoke`, `make test-browser`.

## 1. Principles that decide the shape

These come from the requirements themselves and from the existing architecture.

- **One job lifecycle.** Worker pools, schedules, vision sessions and agents all run on the
  existing durable jobs: leases, grants, re-authorization every 5 s, cancellation, deadlines,
  idempotency. No second queue.
- **One authorization path.** Every new tool goes through `GatewayService._dispatch`: execution
  check, write check, closed input, output schema gate, audit. Kubernetes, OpenShell and workers
  are execution substrates *behind* the gateway, never entry points.
- **Admin is not data.** Orchestration and system-management capabilities (81–90, most of 91–105)
  are admin authority. They go to the operator console's API (ADR-0018), never to ordinary MCP
  callers or agents. A few read-only, non-sensitive summaries may be offered to people as MCP
  tools after review.
- **External effects are a new class.** News sources, calendars and notifications leave the Spark.
  Today `external_effect` capabilities are refused outright. They need a reviewed egress gateway
  (allowlisted destinations), digest-bound approvals (P6.3, already built), and an ADR before
  any is enabled.
- **Telemetry is measured or "unavailable".** For example, GB10 `nvidia-smi` reports no separate
  GPU memory (unified). Nothing is estimated and shown as measured.

## 2. Reconciliation with what exists

| Proposed | What exists today | Decision |
|---|---|---|
| 66–69 vision streams | `analyze_image` (single image, Ollama Qwen4 vision); jobs; lifecycle; viewer | **New**: a session job (a long-running job with heartbeat) plus a frame-ingest endpoint. Observations are released like `analyze_image` output. No new lifecycle |
| 70 `benchmark_vision_models` | PEL-Bench (planner), device timings | **Extend PEL-Bench** with a vision task set; admin or CLI, not an MCP tool for everyone |
| 71 `generate_news_digest` | workflows; `generate_text`; no egress | **Workflow template** after the egress gateway (E5b) |
| 72 `review_presentation` | documents, `analyze_image`, `generate_text`, workflows | **Workflow template** over existing tools plus a PPTX/PDF extractor (E5a) |
| 73 `negotiate_calendar` | approvals; no calendar connector | **Workflow** with external effects, after the egress gateway and approvals (E5b) |
| 74 `start_coding_session` | `run_agent`, OpenShell `compute` | **Agent profile** ("coder") with a workspace sandbox; reuses `run_agent` (E3) |
| 75 `schedule_agent_task` | jobs (`not_before`), grants with expiry | **Scheduler on jobs**: a schedule row that submits ordinary jobs under a live grant; re-checked at each run (E5a) |
| 76 `send_agent_notification` | none | **External effect**, approval-gated (E5b) |
| 77–80 sandboxes | `sandbox/` (Landlock, seccomp, scopes); OpenShell for agent compute | **Internal service**, not MCP tools: one `SandboxBackend` interface with two backends. Status and validation shown in the console (E3) |
| 81–90 orchestration | lifecycle manager, console status, compose | **Console admin API** only. Standalone mode equals today's design. Orchestrated mode is evaluated in E6 |
| Worker pools | `worker_count`, fair claiming, reservations, admission limits | **Extend the job store**: `pool` and `priority` columns, per-pool worker counts and concurrency caps (E2) |
| 91 `get_gpu_status`, 94 `get_thermal_status`, 95 `get_power_status`, 104 `get_system_health` | console status (host memory, apps) | **One `system_health` collector** with console views; at most one people-facing MCP summary after review (E1) |
| 92 `get_memory_status`, 96 `get_resource_reservations`, 98 `get_model_memory_usage` | ResourceLedger, `MemAvailable`, reservations table, console status | **Extend** the console status; reservations already exist (E1) |
| 93 `get_storage_status`, 101 `get_storage_breakdown` | none (only backups record sizes) | **New** collector, read-only (E1) |
| 97 `estimate_job_resources`, 99 `get_resource_forecast` | per-capability memory table, manifest peaks | **New**, built on measured history (E1/E7) |
| 100 `optimize_model_loading` | lifecycle eviction of idle apps | **Existing** eviction; an admin "unload now" action in the console (E1) |
| 102 `manage_storage_quota`, 103 `cleanup_storage` | artifact sweep, payload retention, backups | **Extend** retention with quotas; cleanup stays the existing safe sweep, admin-triggered (E1) |
| 105 `get_system_alerts` | console 24 h refusal counts (R33) | **Extend** to resource alerts: memory pressure, disk, failed apps (E1) |
| Resource-aware planning | PCAD ranks feasible plans by disclosure, then latency, then cost | **Extend PCAD's ranking inputs**; admission stays deterministic (E7) |
| Observability | audit chain, fixed-code logs, `/healthz`, `/readyz` | **Add** a metrics endpoint (no payloads) and evaluated exporters (E1) |

Numbers 66–105 are the owner's proposal numbers, not tool counts. The MCP surface was 23
tools when this was written; it is 36 after E1–E7 (`docs/TOOL_REFERENCE.md`). Most proposed items become console admin actions or internal services, not new MCP tools.

## 3. Dependencies

```text
E1 resource manager + observability ─┬─> E2 worker pools ──> E6 orchestrated mode
                                     ├─> E4 live vision (needs GPU-aware admission)
                                     └─> E7 resource-aware planning
E3 sandbox backends ──> E5a internal agent workflows (coding, scheduling, presentation review)
egress gateway ADR + approvals ──> E5b external workflows (news, calendar, notifications)
R37 encryption at rest ──> any real data; independent review ──> any sensitive use
```

## 4. Phases and acceptance criteria

Every phase follows the project rule: read the playbook first, ADR before code, a regression
test for every fix, and labels proposed, mock-tested, service-tested or device-verified. The
acceptance list in requirement 13 applies to each: unit, integration, security, concurrency,
exhaustion, recovery, revocation, cross-user, benchmarks and a GB10 run.

### E1: Unified resource manager and observability (foundation)

**Status: done (2026-12-21), ADR-0020.** Evidence in `docs/STATUS.md`. Exporters not adopted
(each needs the owner's approval); `/metrics` is ready for them.

- **Scope:** one collector for unified memory (`MemAvailable`, per-app reservations, model weights
  from manifests and live probes), GPU (`nvidia-smi` utilization, temperature and power where the
  GB10 reports them, "unavailable" otherwise), CPU, load, thermal zones, disk by category (models,
  images, artifacts, database, work, caches), container and worker health. Console views and admin
  APIs for these, plus alerts (memory pressure, disk, failed or incompatible apps). Storage quotas
  on the existing retention. A Prometheus-format metrics endpoint on loopback, with no payload
  fields. Exporters (Node Exporter, a GPU exporter) evaluated on ARM64 and GB10 before adoption.
- **Accept when:**
  - every number traces to a source command or file;
  - unsupported readings say "unavailable" (tested with fakes and on the GB10);
  - no metric or log carries a prompt, document, token or result (canary scan);
  - admin-only views are refused to data roles and agents;
  - alerts fire in a drill (memory pressure, disk quota).

### E2: Worker pools on the existing job system

**Status: done (2026-12-21), ADR-0021.** Evidence in `docs/STATUS.md`; throughput per pool in
`docs/BENCHMARKS.md`.

- **Scope:**
  - `pool` (llm, embeddings, ocr, vision, audio, video, analytics, training, agent, simulation,
    cpu) and `priority` on jobs, through a migration;
  - per-pool worker counts and concurrency caps;
  - claiming by priority, then fairness, then age;
  - pool selection checked against reservations (E1);
  - backpressure through the existing admission limits per pool;
  - checkpoint hooks for long jobs that support them.
- **Accept when:**
  - the existing job tests all pass unchanged;
  - priorities are honoured without starvation (aging);
  - a pool at its cap queues, never overcommits;
  - a worker crash is recovered with no duplicate side effect;
  - revocation stops queued and running jobs in every pool;
  - throughput is measured per pool on the GB10.

### E3: Sandbox backends (OpenShell as an option)

**Status: done (2026-12-22), ADR-0022 and ADR-0023.** Both backends pass one boundary suite on
the device. The coder profile `coder_v1` is device-verified with Qwen4 and OpenShell; it needs no
network allowlist, so none was added.

- **Scope:**
  - a `SandboxBackend` interface over today's confined executor and OpenShell;
  - task-specific policies (filesystem, process, CPU, memory, time, network allowlist,
    default deny);
  - temporary credentials only through approved injection;
  - status, policy validation and cleanup shown in the console;
  - a measured comparison (start time, isolation tests, overhead) to decide where OpenShell is
    the default;
  - a "coder" agent profile (`start_coding_session`) with a workspace sandbox, reached through
    `run_agent`.
- **Accept when:**
  - both backends pass the same boundary suite (the 9 OpenShell device tests, generalized);
  - nothing escapes, as shown by tests;
  - every sandbox is audited and reaped;
  - a coding session cannot reach the network or host files unless allowlisted.

### E4: Live vision sessions

**Status: done (2026-12-22), ADR-0024.** Device-verified with Qwen4 on the GB10; the viewer is
served on the tailnet (owner approved) and was checked over the tailnet name.

- **Scope:**
  - read the `live-vlm-webui` playbook first;
  - session jobs: start, update prompt, results, stop;
  - frames pushed by an authorized client (the Mac camera through the host or a companion), with
    configurable sampling;
  - processed by the local VLM under a reservation;
  - observations released like `analyze_image`, with no frames retained unless a policy says so;
  - sessions end on grant expiry or revocation, within the 5 s re-check;
  - a vision task set in PEL-Bench.
- **Accept when:**
  - frames never leave the Spark;
  - nothing is stored by default (tested);
  - revocation ends a live session within seconds;
  - two sessions do not overcommit the GPU;
  - frame-rate and latency are measured on the GB10.

### E5a: Internal agent workflows

**Status: done (2026-12-22), ADR-0025.** Schedules and presentation review, no new engine;
device-verified with Qwen4 on the GB10.

- **Scope:**
  - read the NemoClaw, OpenClaw and Hermes playbooks first;
  - `review_presentation` as a workflow template (extract, then `analyze_image`, then
    `generate_text`, with checks);
  - `schedule_agent_task` as schedule rows that submit ordinary jobs under a live grant.
- **Accept when:**
  - templates pass the existing validator;
  - schedules stop when the grant expires;
  - no new engine is added.

### E5b: External-effect workflows (after an egress ADR)

**Status: built (2026-12-22), ADR-0027.** Feeds and Telegram device-verified on the real
services; the calendar waits on the owner's ICS link.

- **Scope:**
  - an egress gateway (allowlisted destinations, no redirects, response size limits, audit);
  - `external_effect` capabilities enabled only through digest-bound approvals;
  - `generate_news_digest`, `negotiate_calendar`, `send_agent_notification` as templates.
- **Accept when:**
  - no request reaches a destination off the allowlist (tested from every pool and sandbox);
  - each effect has an approval bound to its exact content;
  - revocation stops pending effects;
  - nothing private reaches a destination without a release decision.

### E6: Orchestrated mode (evaluation first)

**Status: done on the Spark (2026-12-22), ADR-0028.** Owner-installed, locked-down K3s v1.36.8;
Ollama, vLLM and ComfyUI run in both modes behind the same adapters (reviewed K3s profiles, device
run 2026-12-23); actions 81–90 in the console only.

- **Scope:**
  - evaluate K3s, the NVIDIA Container Toolkit and the GPU Operator or device plugin on DGX OS,
    ARM64 and GB10, without disturbing the existing Docker and EchoMind workloads;
  - Jobs and Deployments behind the same lifecycle and job interfaces;
  - orchestration actions 81–90 in the console API only;
  - standalone mode stays the default.
- **Accept when:**
  - the same test suites pass in both modes;
  - no pod can reach the gateway's backends or the internet except through MCP-PEL;
  - every component is device-validated before adoption.
- **Risk: high.** Privileged installs, a second container runtime and GPU sharing with EchoMind.
  Each install needs the owner's approval.

### E7: Resource-aware planning

**Status: done (2026-12-22), ADR-0026.** Measured, rounded forecasts; workflows use reviewed
fallbacks when a model cannot run; admission still decides; device-verified on the GB10.

- **Scope:**
  - give PCAD and the planner measured inputs (app availability, memory, GPU load, thermal,
    worker queues, priority, history-based duration estimates);
  - the planner only recommends; admission and policy decide.
- **Accept when:**
  - a plan never runs past admission;
  - PEL-Bench scenarios with resource pressure pick feasible plans;
  - the planner never sees private data in resource inputs.

## 5. Technical risks

| Risk | Where | Mitigation |
|---|---|---|
| Kubernetes on DGX OS and GB10 (ARM64 GPU operator support, runtime conflicts, privileged install) | E6 | Evaluate in isolation; owner approval per install; standalone stays default |
| External effects open an egress path | E5b | Egress gateway ADR, allowlists, approvals, no effect without a release decision |
| Live camera frames are highly sensitive | E4 | No retention by default, frames processed in memory, session-bound grants, viewer-only release of images |
| Admin tools leaking into the data plane | E1, E6 | Console API only; the policy loader already refuses mixed authorities |
| Telemetry overstated (GB10 has no separate GPU memory reading) | E1 | "Unavailable" by rule; tests with fakes |
| Two large models compete for unified memory | E2, E4 | Reservations from E1, eviction rules, per-pool caps |
| Scope growth breaks MVP guarantees | all | Gate in section 0; full regression suite green at every phase |
| No encryption at rest today | all | R37 before any real data; E1 storage manager reports it |

## 6. What changes in existing documents

- `CLAUDE.md`: a section pointing here, with the gate.
- `docs/PHASE_PLAN.md`: a pointer to phases E1–E7 after P9.
- `docs/IMPLEMENTATION_BLUEPRINT.md`: an appendix pointing to the saved requirements. The
  blueprint text itself is unchanged.
