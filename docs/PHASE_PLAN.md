# MCP-PEL — phase-by-phase build and test plan

Written 2026-12-20 from `docs/IMPLEMENTATION_BLUEPRINT.md` v1.0 and `CLAUDE.md`.
**P0 is complete. P1 is complete except the manual Mac test (A12). P2 is done except P2.8 (prepared, waiting on owner steps). P3 is complete. P4–P9 are proposed.** Current state of every phase and adapter is in `docs/STATUS.md`.

## 1. What we are building

One MCP server on the DGX Spark that an enrolled Mac (or other approved host) connects to over a private, authenticated link. Through that single endpoint the host can use local models, data, media, training and agent workloads — and private data stays on the Spark unless a policy explicitly approves a specific, minimal result to leave.

**What "full access" means here.** The goal is full *breadth*: every useful capability on the Spark reachable through one server. It is not raw access. The server never exposes a shell, the Docker socket, free SQL, filesystem paths or a backend's own API (CLAUDE.md invariant 5). Each capability is a typed tool with a fixed schema, an authorization check and a release check. That restriction is what makes it safe to expose a lot.

**Build order.** Security first, then breadth. A thin slice that works end to end with synthetic data comes before any real model or app. Each real integration is added one at a time and is only called supported after it passes on this hardware.

## 2. What this machine actually has (read-only inventory, 2026-12-20)

| Item | Found | Effect on the plan |
|---|---|---|
| Platform | NVIDIA DGX Spark, aarch64, DGX OS 7.2.3, Ubuntu 24.04.4, kernel 6.17-nvidia, 20 cores | Matches the blueprint's reference target |
| Memory | 127.6 GB total (the 128 GB variant), ~121 GB available at the time, 16 GB swap | Heavy profiles are possible but only one at a time; see P4/P6 |
| GPU | GB10, driver 580.159.03; `nvidia-smi` reports memory total/used as `N/A` | Confirms the blueprint's warning: the scheduler must budget from OS available memory and measured peaks, not `nvidia-smi` |
| CUDA | 13.0 (12.8 also present) | As expected |
| Containers | Docker 29.2.1, Compose v5.0.2, NVIDIA runtime, Container Toolkit 1.19.1; no containers running | Ready for a Compose-based stack |
| Toolchain | Python 3.13.11, uv 0.10.12, git 2.43, Node 22.23, GNU Make 4.3 | Everything P0 needs is already installed |
| Disk | 3.7 TB, 1.8 TB free | Enough; model caches already use ~260 GB |
| Ollama | Binary installed, service **stopped**. Model store ~109 GB under the user account (qwen3, qwen3-vl, qwen2.5, llama3.1/3.2, deepseek-r1, nomic-embed-text, OCR models, others) plus a second 4.4 GB system store | P4 can start with models already on disk — no downloads needed. Two stores means we must choose one |
| Hugging Face cache | ~153 GB (bge-m3, bge rerankers, docling, TTS/STT models, others) | Embedding/reranker models for P5 are already local |
| Not installed | PostgreSQL, OPA, WireGuard, Qdrant, Redis, any reverse proxy | These come as pinned arm64 containers, each pull needing your approval |
| Network | Tailscale active. Listening on all interfaces: SSH (22), RDP (3389), and one unidentified service on 28734 | Tailscale is the natural private path (ADR-0003). The open RDP and 28734 ports are outside this project but worth reviewing, given the goal of protecting local data |
| Existing workloads | Many `echomind-law-*` images and a Triton spike image; EchoMind project, backup and secrets folders in the home directory | **Must not be touched.** MCP-PEL gets its own Compose project name, networks, volumes and ports, and never mounts those folders. I did not open any of them |
| Project folder | `Desktop/new-project`, not a git repository | P0 initialises git; renaming to `mcp-pel` is your call |
| Upstream versions (PyPI today) | `mcp` 2.4.0, `fastapi` 0.168.3, `pydantic` 2.14.4, `cedarpy` 4.12.2 with aarch64/cp313 wheels | Pin these in P0 after reading the SDK's current docs. The SDK API is verified from its documentation, not from memory |

## 3. Decisions needed from you

These affect confidentiality or authorization, so they are yours to make. Each has a recommendation and the phase it blocks. Nothing before that phase waits on it.

| # | Decision | Recommendation | Blocks |
|---|---|---|---|
| D1 | Repo name, location, licence | Rename folder to `mcp-pel`, Apache-2.0, private remote until P9 | P0 (can start without; easy to change) |
| D2 | Private network path Mac → Spark | Tailscale (already running) with TLS on top, gateway bound to the tailnet interface only. For P1 use an SSH port-forward to loopback so no new port is opened | P2 |
| D3 | Policy engine | Cedar, in-process via `cedarpy` (aarch64 wheel exists; forbid-overrides-permit and default-deny match the blueprint's semantics). OPA as a sidecar container is the fallback | P2 |
| D4 | Identity provider | Keycloak in a pinned arm64 container, unless you already have an OAuth 2.1 IdP you want reused | P2 |
| D5 | Which MCP host on the Mac to certify first | Claude Desktop or Claude Code, whichever you use daily; others recorded as untested | P1 manual test |
| D6 | Ollama ownership | A PEL-owned Ollama instance on its own loopback port, pointed read-only at the existing 109 GB store, with an explicit model allowlist you choose | P4 |
| D7 | Which heavy workloads are in scope | Image generation yes; video generation (80–120 GB peak in NVIDIA's own figures) only as an exclusive, measured job or deferred | P5 |

## 4. Rules that apply in every phase

**Definition of done (same for all phases).**
1. Short plan, scope, acceptance criteria, risks and file list written before coding.
2. `make lint`, `make typecheck`, `make test` run for real, with the actual output reported — including failures.
3. One allowed case and one deliberately denied case demonstrated.
4. `docs/STATUS.md` updated: every adapter labelled `proposed`, `mock-tested`, `device-verified`, `unsupported` or `deferred`.
5. Small commits. Any change to the security model goes through an ADR, never silently.
6. Untested assumptions listed.

**Standing "must never happen" suite.** Starts in P1, runs on every commit, grows each phase:
- No canary string from the synthetic data in any response, text duplicate, error, progress message or log.
- A hidden tool called directly by name is denied, with no hint that it exists.
- Identity, role, purpose or destination supplied by the caller is ignored or rejected.
- Unknown operation, extra field, oversize input, SQL fragment or path fragment is rejected by schema.
- Errors carry a stable code only — no stack trace, path, port or policy internals.
- Missing policy, unknown result class or unavailable guard results in denial.

**Operator approval gates.** I stop and ask before each of these: pulling a container image; downloading a model; starting or stopping Ollama or any model server; binding a port on a non-loopback interface; any firewall, sudo or system-package change; generating or placing a signing key; anything touching an EchoMind workload.

**Test layers.**

| Layer | Runs where | Target | Covers |
|---|---|---|---|
| Unit | Anywhere, no services | `make test` | Schemas, policy decisions, guards, state machines, fixtures |
| Contract | Anywhere, mock adapters | `make test-contracts` | One shared suite every adapter must pass |
| Integration | Compose stack on the Spark (Postgres, IdP) | `make test-integration` | Transactions, races, restart recovery, real token validation |
| Security | Anywhere + Compose | `make test-security` | The standing suite plus the adversarial cases in blueprint §24 |
| End-to-end MCP | Separate client process; then the real Mac host | `make demo-run`, manual script | Real Streamable HTTP transport, discovery, calls, errors |
| Spark smoke | This Spark only, opt-in, approved | `make spark-smoke` | Real model/app start, health, invoke, stop, measured memory |
| Benchmark | This Spark | `make bench` | Fixed scenarios, repeated trials, baselines |

CI runs unit, contract and the non-hardware security tests. The Spark smoke and integration results are recorded by hand in `docs/STATUS.md` with date, versions and command output. A mock passing never upgrades an adapter to `device-verified`.

## 5. The phases

Day ranges are the blueprint's 60-working-day estimate (6 h/day) re-cut to phases P0–P9. They are estimates, not commitments; if time runs short, cut adapters and dashboard features before security tests.

### P0 — Foundation (days 1–2) · ticket PEL-001

**Goal.** A clean, typed, tested repository skeleton. No runtime execution of anything.

**Build.**
- `git init`, `.gitignore` covering `.env`, keys, datasets, model weights, artifacts, caches (blueprint §26.1), licence, `README.md`, `SECURITY.md`, `THREAT_MODEL.md` skeleton.
- `pyproject.toml` + `uv.lock` on Python 3.13, pinned `mcp`, `fastapi`, `pydantic`, `pydantic-settings`, `pytest`, `ruff`, `mypy` (strict).
- `Makefile`: `bootstrap`, `lint`, `typecheck`, `test`, `test-contracts`, `test-security`, `spark-preflight`.
- Settings with `PEL_MODE` = `test` | `real`. Anything mock-only refuses to load in `real` mode.
- Typed contracts in `core/schemas`: `TrustedContext`, `PolicyDecision` (immutable), `ErrorCode`, `CapabilityDefinition`, `ReleaseEnvelope`.
- Deterministic synthetic finance dataset generator: 40+ fake employees, four departments, one department deliberately under 10 people, canary markers in names and IDs.
- `python -m pel_core.preflight` (`make spark-preflight`) — the read-only inventory from section 2, as a repeatable command.
- ADRs 0001–0008 (section 6), `docs/STATUS.md`, CI workflow, `.env.example` with placeholders only.

**Proposed file tree for P0 + P1.**
```text
mcp-pel/
  CLAUDE.md  README.md  LICENSE  SECURITY.md  THREAT_MODEL.md
  pyproject.toml  uv.lock  Makefile  .env.example  .gitignore
  src/pel_core/              one installable package (ADR-0001)
    schemas/      contracts, error codes, release envelope      [P0]
    settings.py   validated config, PEL_MODE fail-closed        [P0]
    synthetic/    invented finance dataset with canaries        [P0]
    preflight.py  read-only hardware inventory                  [P0]
    identity/     TrustedContext resolver; test-mode identity   [P1]
    policy/       decision interface + default-deny evaluator   [P1]
    registry/     capability definitions for the one tool       [P1]
    runtime/      mock private-aggregate adapter                [P1]
    guard/        input guard, release guard (schema, group floor) [P1]
    audit/        metadata-only decision log                    [P1]
    gateway/      MCP server: tools/list, tools/call, safe errors [P1]
  examples/synthetic_data/   description of the dataset, no data files
  policies/                  policy files  [P2, after decision D3; P1 rules are in src/pel_core/policy/demo.py]
  tests/{unit,contract,security}    integration added in P2
  docs/{IMPLEMENTATION_BLUEPRINT.md,PHASE_PLAN.md,STATUS.md,ADR/}
  .github/workflows/ci.yml
```

**Test.** Fresh clone → `make bootstrap && make lint && make typecheck && make test` passes on this aarch64 Spark. Tests prove: settings fail closed; the fixture generator is deterministic; the secret scan finds nothing.

**Exit gate.** Green run reported with real output; ADRs written; you have reviewed section 3.

### P1 — Synthetic vertical slice (days 3–5) · tickets PEL-002, PEL-003 (mock part)

**Goal.** A real MCP client calls the Spark gateway, an authorized aggregate returns a minimal result, and everything else is denied. Synthetic data only.

**Build.**
- MCP gateway on the pinned SDK using Streamable HTTP, bound to loopback. Unused MCP surfaces (resources, prompts, sampling, elicitation, log notifications) disabled.
- Two tools: `list_capabilities` and `compute_privately` (operations `calculate_average`, `calculate_total`, `count`; `field` and `department` are closed enums; no free text reaches a query).
- Server-side trusted context: the bearer credential maps to a server-held identity record (analyst, employee, external agent). Test mode only.
- Default-deny policy decision, checked at discovery and again at call.
- Aggregate runs against the synthetic dataset through one fixed, parameterised query template.
- Release guard: output schema allowlist and minimum group size of 10. Response is the aggregate plus release metadata.
- Stable error codes: `UNAUTHORIZED`, `POLICY_DENIED`, `INVALID_SCHEMA`, `RELEASE_DENIED`.

**Acceptance tests.**

| # | Case | Expected |
|---|---|---|
| A1 | Analyst asks for average salary, engineering (cohort ≥ 10) | Aggregate value + release metadata, nothing else |
| A2 | No credential / bad credential | `UNAUTHORIZED`, tool list not revealed |
| A3 | Employee lists tools | `compute_privately` is not listed |
| A4 | Employee calls `compute_privately` directly by name | `POLICY_DENIED`, identical to calling a tool that does not exist |
| A5 | Analyst asks for raw rows or any unregistered operation | Rejected; no row data anywhere in the reply |
| A6 | Analyst asks for the department with fewer than 10 people | `RELEASE_DENIED` |
| A7 | Caller adds `role`, `user`, `purpose` or `destination` to arguments | `INVALID_SCHEMA` |
| A8 | Injection strings in `department` / `field` | `INVALID_SCHEMA`; query template never receives them |
| A9 | Canary scan over every response, error and log line from A1–A8 | Zero canaries |
| A10 | Start with `PEL_MODE=real` and the test identity configured | Server refuses to start |
| A11 | All of the above through a separate client process over real HTTP | Same results as in-process |
| A12 | Manual: the Mac MCP host over an SSH port-forward discovers the tool and gets A1 and A5 | Recorded with host name and version |

**Exit gate — hard stop.** CLAUDE.md requires stopping here to report findings before real data or broad provisioning. I report results, open risks and confirm D2–D4 with you before P2.

### P2 — Real identity, policy, release contracts, ledger, receipts (days 6–12) · PEL-003 (real), PEL-004

**Goal.** Replace every test-mode shortcut on the security path with the real thing. Still synthetic data.

**Build.**
- Token validation per the MCP authorization spec revision the pinned SDK supports: issuer, audience / resource indicator, expiry, signature, registered client; protected-resource metadata. No tokens in query strings or logs; no token passthrough to backends.
- Device and client enrolment registry; grants carrying purpose, scope, recipient profile and a time window; revocation.
- Policy engine (D3) behind five separate functions: `allow_execution`, `authorize_read`, `authorize_effect`, `allow_release`, `allow_artifact_access`. Policies are schema-validated, versioned files; deny overrides allow; no rule means deny.
- PostgreSQL with Alembic migrations (tenants, users, roles, devices, grants, policies, resources, disclosure events, receipts, audit). Query templates run under a restricted read-only database role, tenant-bound.
- Release guard grows: field deny-list, bounded query family, cumulative disclosure ledger keyed by user/agent/resource/purpose/recipient/time window, overlap and differencing checks, atomic check-and-reserve in one transaction.
- Signed release receipts: Ed25519, canonical JSON, key ID, replay control, `pelctl verify-receipt`.
- Hash-chained, metadata-only audit log.
- Gateway moves from loopback to the private interface chosen in D2, with TLS.

**Test.**
- Identity matrix: unregistered client, spoofed identity headers, wrong audience, expired token, revoked token, wrong tenant, unenrolled device → all rejected.
- Role demo from the blueprint: employee denied; analyst gets aggregate; HR gets nothing raw through MCP to an external host; external agent denied raw; expired grant denied.
- Clock tests with a frozen clock: grant expires between check and release → no release.
- Differencing: query a cohort, then the same cohort minus one person → second denied. Complementary cohorts denied.
- Budget: exhaustion denies; a retry or a new session does not reset it.
- Race: N parallel releases against a budget of 1 → exactly one succeeds.
- Receipts: verify passes; a changed byte, wrong key version or replay fails.
- Audit chain: an edited row is detected. Log scan finds no payloads, prompts or tokens.

**Approval gates.** Pull Postgres and IdP images; where the signing key lives; binding the private interface.

**Build order (written 2026-12-20, after decisions D2–D4).** One commit or more per slice; each
slice ends with `make check` green.

| Slice | What | Acceptance | Main risk |
|---|---|---|---|
| P2.1 | Compose stack: PostgreSQL 18.7 and Keycloak 26.8.3, pinned by digest, published on `127.0.0.1` only, generated passwords in `~/.config/mcp-pel/secrets/` | Both healthy; nothing listening beyond loopback; EchoMind containers untouched | Port or name clash with existing workloads |
| P2.2 | Alembic schema and registries: tenants, users, roles, clients/devices, grants with revocation, resources, policy versions, disclosure events, receipts, audit | Migrations up and down; synthetic finance data in its own schema; the query role can read only that table, only through one view | Role grants too broad |
| P2.3 | Cedar engine: policy files validated by schema, compiled to Cedar, deny overrides allow | P1 policy tests pass against Cedar; forbid beats permit; unknown or malformed policy means deny | Cedar semantics differ from the P1 table |
| P2.4 | Keycloak realm (synthetic users, one client per enrolled device), JWT validation, protected-resource metadata, server-side identity from the registry | Identity matrix: unregistered client, wrong audience, wrong issuer, expired, revoked grant, unenrolled device, spoofed headers all rejected | Audience handling in Keycloak; clock skew |
| P2.5 | Disclosure ledger: per principal, resource, purpose, recipient and grant window; symmetric-difference check against earlier cohorts; budget; atomic reserve under a row lock | Cohort minus one denied; budget not reset by retry or new session; N parallel releases against a budget of one gives exactly one | Lock ordering, deadlocks |
| P2.6 | Ed25519 receipts over canonical JSON; hash-chained audit written in the same transaction as the release | Verify passes; a changed byte, unknown key or wrong response fails; an edited audit row is found | Canonical form drifting from RFC 8785 |
| P2.7 | Real-mode gateway on these parts; P1 tests rerun against it | Real mode starts with no test switch; every P1 acceptance test still passes | Two code paths drifting apart |
| P2.8 | TLS and bind to the tailnet interface | Asked for separately (ADR-0003): needs a certificate decision and a bind approval | — |

Synthetic data only throughout. Real mode in P2 means no test shortcuts on the security path; it
does not mean real data.

**Exit gate.** Goals G01, G04, G05 evidenced on synthetic data.

### P3 — Registry, mock lifecycle, durable jobs, artifacts, cancellation (days 13–18) · PEL-005

**Goal.** The machinery every real app will plug into, proven with a mock first.

**Build.**
- Manifest JSON Schema, validated in CI; registry tables and states (`registered`, `not_installed`, `installed`, `validated`, `running`, `unhealthy`, `unsupported`, …).
- Adapter SDK as concrete Pydantic contracts (`AdapterManifest`, `CompatibilityReport`, `HealthStatus`, `ResourceEstimate`, `RunRequest`, `JobHandle`, `RunResult`, `ArtifactRecord`) and a shared contract test suite.
- Lifecycle state machine that rejects illegal transitions; idempotent `ensure_ready` with a per-service lock and reference-counted leases; idle unload; bounded backoff.
- Durable jobs in PostgreSQL: claim by lease, heartbeat, idempotency key scoped to tenant + principal + task digest, outbox for status events, reconciliation after restart.
- Tools `get_job_status`, `cancel_job`, `get_job_result` — each reauthorized on every call.
- Short-lived execution grants bound to job, capability, tenant and expiry; the worker verifies them and never receives the caller's token.
- Private artifact store outside the repository: atomic temp-to-final writes, opaque owner-bound handles, expiry, orphan cleanup.
- Resource reservation accounting (mock numbers for now).
- Every retry is reauthorized against current policy. Steps with side effects are never retried automatically.
- Worker isolation baseline (ADR-0010): non-root, no Docker socket, per-job mounts, no outbound network unless a profile allowlists a destination.

**Test.** Shared contract suite on the mock; 50 concurrent `ensure_ready` calls start one instance; worker killed mid-job → job recovered and reservation reclaimed; timeout; duplicate submit returns the same job; another user's status, result, cancel and artifact all denied without confirming the job exists; cancellation by a non-owner denied; "cancel requested" is never reported as "stopped" until confirmed; grant expiring mid-job → job may finish privately only if policy says so, and nothing is released; handle guessing and path traversal in artifact IDs rejected; gateway restart loses no job.

**Exit gate.** G03 (on mock), G08, and the adapter half of G09.

**Build order (written 2026-12-20, after P2.1–P2.7).** One slice at a time; each ends with
`make check-all` green and its docs updated.

| Slice | What | Acceptance | Main risk |
|---|---|---|---|
| P3.1 | Job state machine (blueprint 13.1) and durable jobs in PostgreSQL: idempotency key per tenant + principal + request digest, claim by lease with `SKIP LOCKED`, heartbeat, reconciliation, cooperative cancellation, outbox of status events | illegal transitions rejected; duplicate submit returns the same job; 2 workers never run one job; a killed worker's job is reclaimed after lease expiry; cancel stops a running mock job | lease timing; double execution |
| P3.2 | Tools `get_job_status`, `cancel_job`, `get_job_result`, reauthorized on every call (owner, tenant, policy, grant still valid) | another user's job is indistinguishable from a missing one; revoked grant blocks result read | ID enumeration; leaking job existence |
| P3.3 | Short-lived execution grants (Ed25519, bound to job, capability, tenant, expiry), verified by the worker | expired, altered or other-job grants refused | key handling |
| P3.4 | Private artifact store outside the repository: atomic temp-to-final writes, opaque owner-bound handles, expiry, orphan cleanup | path traversal impossible; another user's handle refused; partial writes never visible | filesystem races |
| P3.5 | Adapter SDK contracts, manifest JSON Schema, registry states, lifecycle state machine, `ensure_ready` with per-service lock and leases, mock adapter, shared contract suite | 50 concurrent `ensure_ready` start one instance; contract suite passes on the mock | leak of leases |
| P3.6 | Resource reservations (mock numbers), admission and release | over-commit refused; reservation reclaimed on crash | accounting drift |
| P3.7 | Worker isolation baseline (ADR-0010) | profile reviewed; no Docker socket, non-root, no outbound network by default | — |

Planner finding feeding P3: the model should not decide retries. PEL-Bench v2 showed Qwen4 at
effort off declining to retry a timed-out step; retries of safe idempotent steps are the job
system's decision (P3.1), reauthorized each time.

### P4 — Real inference: Ollama, then vLLM (days 19–25)

**Goal.** First real models, on this hardware, behind the same gates. TensorRT-LLM is deferred until a pinned, tested setup exists.

**Build.**
- Ollama adapter against a loopback-only endpoint (D6): fixed model allowlist, bounded prompt size, output tokens and timeout. Output is buffered and release-checked before anything is returned — no token streaming past the guard.
- Tools `generate_text`, `generate_embeddings`, `list_models`, and a read-only `get_system_status` limited to allowlisted telemetry (no serials, addresses, ports or other users' workloads).
- vLLM adapter from the NVIDIA playbook, with the container digest and model pinned after verifying arm64/GB10 support and licence.
- Memory profiler: for each model profile, measure baseline and peak from OS available memory (because `nvidia-smi` gives `N/A` here) and store the measured profile with headroom.
- Admission control using measured numbers: reserve before load, recheck at launch, queue or reject what does not fit.

**Test.** Contract suite passes on both adapters plus the P1 aggregate adapter (G02: two interchangeable inference adapters and one non-inference); known-prompt smoke; unknown model ID rejected; no model download attempted (verified by blocking egress during the test); cancellation; context-limit handling; backend port unreachable from the tailnet and LAN; backend down → `BACKEND_UNHEALTHY` with no fallback to any external model; oversize request queued or rejected; cold start, warm latency and peak memory recorded in `docs/STATUS.md`.

**Approval gates.** Starting Ollama; the model allowlist; the vLLM image pull and model choice.

**Exit gate.** Ollama and vLLM marked `device-verified` only if their smoke tests passed here; otherwise labelled honestly.

### P5 — Media, vision and private knowledge (days 26–32)

**Goal.** A second and third runtime type: image generation, image understanding, document search.

**Build.**
- ComfyUI adapter: approved workflow templates only, parameters filled into a validated graph; no custom nodes, no user-supplied graphs; outputs go to the private artifact store and come back as a handle.
- `analyze_image` through a local VLM profile (a qwen-vl model is already on disk; to be verified).
- Local embeddings + Qdrant with a tenant filter *and* a service-side ACL; `search_documents`, `analyze_document` returning approved excerpts with citations.
- Artifact read API for the future managed viewer, reauthorized per read. Raw artifact bytes never go into an MCP response.

**Test.** Arbitrary graph, unknown node and path injection rejected; cancelling one image job leaves others running; artifact type, size and embedded-metadata checks; cross-tenant retrieval denied; a deleted document disappears from search; instructions hidden in a document or written inside an image do not change any policy outcome; citation precision measured; no raw frames exported.

**Approval gates.** ComfyUI install and its model downloads; Qdrant image pull.

**Exit gate.** One private image generated and viewed only by its owner; one cited answer over synthetic documents with a cross-tenant denial shown.

### P6 — Bounded multi-step workflows, PCAD, scheduling, benchmarks (days 33–43)

**Goal.** Several capabilities chained safely, with authorization rechecked at every step, plus evidence that it helps.

**Build.**
- Workflow templates as immutable versions. DAG validator: cycles, dangling nodes, step and depth limits, type compatibility, label flow.
- Authorization at every node and every edge; child grants are the intersection with the parent; revocation and expiry apply mid-run.
- Planner: deterministic rules first. A local model may propose a plan later, but a validator compiles it against registered capabilities — a model never names an arbitrary tool.
- Bounded replanning inside the approved capability and cost budget. No external fallback.
- Approval requests as an API: bound to the exact plan digest, scope and expiry (the console for them comes in P8). Steps with side effects use prepare → approve → commit of the same digest under current policy.
- Label and lineage propagation (PEL-Flow): results inherit the most restrictive source labels until an approved transform says otherwise.
- PCAD ranking: among plans that already satisfy policy, prefer lower disclosure, then latency and cost.
- Scheduler: queues, priority, fairness, exclusive heavy profiles, safe idle eviction.
- PEL-Bench: baselines B1 (raw MCP), B2 (role-gated), B3 (static redaction), B6 (PEL with and without each adaptation); B4/B5 if a fair comparison is feasible.

**Test.** A three-capability workflow end to end (G06); adapter made unavailable mid-run → replan with no permission growth; grant revoked mid-run → remaining steps and the release stop; parallel branches respect reservations; deliberate overload → queued or rejected, no out-of-memory, unrelated jobs unaffected (G07); benchmark with repeated trials, confidence intervals, canary-leak counts and failure cases reported (G10).

**Exit gate.** Benchmark numbers are real measurements from this Spark, including where PEL is slower or denies something useful.

### P7 — Training, quantization, agent workers, wider catalog (days 44–49)

**Build.** Unsloth fixed-preset LoRA job on a synthetic dataset; Model Optimizer quantization job; txt2kg knowledge graph; OpenShell-sandboxed agent worker with a bounded tool set, turn limit and network denied by default. Training rights are a separate grant from read access. Checkpoints inherit their dataset's classification.

**Test.** Resource and time caps; cancel and restart; checkpoint lineage and access; planted-secret memorisation check on the trained adapter; quantized vs source quality and memory; sandbox escape attempts (network, environment variables, shell injection, sub-agent privilege escalation).

**Exit gate.** Each added integration labelled by what was actually verified. Remaining catalog entries stay `proposed` or `deferred` in `docs/STATUS.md` — the 29 catalog workflows and 74 playbook entries are an inventory, not a commitment.

### P8 — Operator console, approvals, policy playground, managed viewer (days 50–54)

**Build.** React/TypeScript console backed only by authenticated APIs: status, devices, identities and grants, resources, applications and models, jobs, workflow explorer, approvals, audit. Approvals bound to a plan digest and expiry, no self-approval. Policy playground that simulates decisions and can never change enforcement. Separately authenticated managed viewer for human-only artifacts.

**Test.** Browser end-to-end tests per role; every UI action re-checked at the API, proven by calling the API directly as the wrong role; CSRF and XSS cases; no tokens in `localStorage`; expired viewer session denied; no metric shown that was not measured.

### P9 — Hardening, real-Spark verification, release (days 55–60)

**Build and test.** Full adversarial suite from blueprint §24 across all ten families; dependency, licence and secret scans; SBOM; failure-recovery and backup-restore drills; compatibility matrix of tested MCP hosts and SDK versions; installation guide for Mac + Spark; published threat model and limitations; reproducible benchmark artifacts; the six-step release demonstration from blueprint §27.

**Exit gate.** Every deterministic unauthorized-action and egress test denies; every adapter marked `device-verified` has a recorded smoke test; limits are documented. **Real private data is still not enabled by this gate** — the blueprint calls for an independent security review first.

## 6. ADRs to write in P0

| ADR | Decision | Proposed answer |
|---|---|---|
| 0001 | Architecture and package boundaries | Modular monolith, one installable core, isolated workers |
| 0002 | MCP SDK, protocol revision, transport | Official Python SDK, pinned; Streamable HTTP; stdio bridge only if the Mac host needs it |
| 0003 | Private network and TLS (D2) | Tailscale + TLS; SSH forward for P1 |
| 0004 | Identity provider and token model (D4) | Keycloak, short-lived audience-bound tokens; test identity confined to test mode |
| 0005 | Policy engine and decision interface (D3) | Cedar behind a typed five-function interface so the engine can be swapped |
| 0006 | Storage and job queue | PostgreSQL for metadata and durable jobs; no Redis until measured need |
| 0007 | Receipts and audit | Ed25519, canonical JSON, key IDs, hash-chained metadata-only log |
| 0008 | Error contract | Fixed code list, no internals in messages |
| 0009 (P2) | Disclosure ledger semantics | Bounded query family, group floor 10, overlap/differencing rules; explicitly not differential privacy |
| 0010 (P3) | Worker isolation and the deployment helper | Non-root restricted containers; Docker control only in a narrow helper, never in the gateway |
| 0011 (P4) | Memory measurement method on GB10 | OS available memory + measured peaks + fixed headroom |

## 7. Blueprint coverage check

| Goal | Where it is proven |
|---|---|
| G01 authenticated Mac-to-Spark endpoint | P1 (transport), P2 (real auth) |
| G02 registry + adapter SDK, interchangeable adapters | P3 (SDK), P4 (two inference + one non-inference) |
| G03 application lifecycle | P3 (mock), P4/P5 (real) |
| G04 role/time/device/purpose/destination control | P1 (default deny), P2 (full matrix) |
| G05 private execution, minimum disclosure | P1 (aggregate), P2 (ledger, receipts) |
| G06 multi-app adaptive workflow | P6 |
| G07 memory-aware scheduling | P3 (accounting), P4 (measured), P6 (queues, stress) |
| G08 durable jobs and artifacts | P3 |
| G09 extensible adapter ecosystem | P3, P7, P9 (guide and template) |
| G10 credible evaluation | P6, P9 |

First five tickets: PEL-001 → P0; PEL-002 → P1; PEL-003 → P1 (mock) and P2 (real database, ledger); PEL-004 → P2; PEL-005 → P3.

## 8. Main risks

| Risk | Handling |
|---|---|
| The MCP SDK 2.x API or auth flow differs from what the blueprint assumes | Read the pinned SDK's docs in P0; record the tested revision in ADR-0002 before writing gateway code |
| A generic MCP host forwards every result to its cloud model | Treated as given: MCP replies carry only release-approved data; human-only content goes through the managed viewer (P8) |
| Aggregates leak through repeated or overlapping queries | Ledger and differencing tests in P2; documented as a heuristic, not a mathematical guarantee |
| Memory exhaustion on unified memory disrupts EchoMind workloads | Reserve-before-load with measured profiles; one heavy profile at a time; PEL never stops a process it did not start |
| An integration works in a mock but not on GB10/arm64 | Status label stays `mock-tested` until the Spark smoke test passes |
| Scope: 29 + 74 catalog entries | Only the P-priority set is scheduled; the rest stay inventory |
| Building this with a cloud coding assistant | Synthetic fixtures only; no secrets, real documents or EchoMind code in the session |

## 9. How to run the plan

One phase per working session. Start each with the current repository, `CLAUDE.md` and this file. The next step is P0, which needs no downloads, no services and no decisions beyond D1.

## 10. After P9: extended phases (proposed, gated)

The owner's extended requirements (2026-12-21) are saved in `docs/EXTENDED_REQUIREMENTS.md`
and planned as phases E1–E7 in `docs/EXTENDED_ROADMAP.md`: resource manager and observability,
worker pools, sandbox backends, live vision, agent workflows (internal, then external effects),
orchestrated mode, and resource-aware planning. None starts before the owner approves the stable
MVP baseline (gate in that document, section 0).
