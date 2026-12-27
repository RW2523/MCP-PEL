# Architecture

MCP-PEL is a modular monolith (ADR-0001): one Python package, `pel_core`, run as two processes
with different authority, plus backing services and model applications that each run in their own
locked-down container. Everything listens on 127.0.0.1 of the DGX Spark. The specification is
[IMPLEMENTATION_BLUEPRINT.md](IMPLEMENTATION_BLUEPRINT.md); decisions are in [ADR/](ADR/README.md).

## Processes and authority

| Process | Port | Authority | Database role |
|---|---|---|---|
| Gateway (`python -m pel_core.gateway`) | 8765 | Data authority: MCP tools, jobs, releases, the managed viewer at `/viewer`, the workspace at `/workspace`, the application API at `/api/v1` (off by default), the egress gateway (off by default) | `pel_app` (control plane), `pel_query` (aggregate function only), `pel_hr` (the two HR record functions, viewer only; ADR-0031) |
| Operator console (`python -m pel_core.console`) | 8766 | Admin authority only: status, job metadata, approvals, audit, policy playground, system, orchestration, catalog, severe-violation alerts; `/metrics` on loopback | `pel_console` (no data, no payloads) |
| `pelctl` (run by a person) | — | Operator commands: keys, registry seeding, revocation, approvals | `pel_migrator` |

The two authorities never share a process, a database role or a Keycloak client, and the policy
loader refuses any policy that mixes them (ADR-0018).

## Backing services and applications

| Component | Port | Runs as | Notes |
|---|---|---|---|
| PostgreSQL 18.7 | 54329 | container, compose `mcp-pel` | registry, jobs, ledger, receipts, audit, approvals, app state |
| Keycloak 26.8.3 | 18080 | container | sign-in only; MCP-PEL's registry decides who is who |
| Qdrant 1.20.4 | 6333 | container, read-only, API key | document vectors, filtered by tenant and allowed documents |
| Ollama 0.40.25 | 11435 | container, started on demand | Qwen4 chat and vision, embeddings |
| vLLM (Qwen4-35B-A3B-FP8) | 8000 | container, on demand | the planner; text only |
| ComfyUI 0.28.2 | 8188 | container, on demand | one reviewed image template |
| OpenShell 0.1.12 gateway | 17670 (mTLS) | user service | one sandbox per agent computation, no network |
| Prometheus 3.13.7, Grafana 13.3.4 | 9090, 3000 | containers, on request | scrape only the console's `/metrics`; no egress (ADR-0030) |
| K3s 1.36.8 (optional) | 6443 (loopback) | owner-installed system service, not at boot | `PEL_ORCHESTRATOR=k3s`: the same apps as locked-down Deployments (ADR-0028) |

Every MCP-PEL container: pinned image, no outbound route (`mcp-pel-noegress`), dead DNS resolver,
non-root, read-only root filesystem, all capabilities dropped, process and memory caps.

## One tool call, in order (ADR-0009)

1. **Transport**: Streamable HTTP on loopback; Host and Origin checked; the bearer token is
   verified (RS256, issuer, audience, scope, lifetime of at most 15 minutes).
   An application token (`pel-api`) works on the application API only, and an MCP token never does there.
2. **Identity**: the registry resolves the person, tenant, roles, device, grant, purpose and any
   agent delegation now. Caller-supplied identity is refused.
3. **Discovery**: only tools whose execution (and, for writes, effect) policy allows; for an application, only
   within the scopes the owner gave it (ADR-0045).
4. **Execution policy** (Cedar), then **effect policy** for writes (ADR-0019).
5. **Input guard**: size limit, closed typed model, no coercion.
6. **Read and release policy** before any computation: no work for an output that could never
   be released.
7. **Compute**: a fixed function (aggregate), or a job for an application.
8. **Release guard and ledger**: group floor, budget, differencing, yes/no caps, written with
   the receipt and the audit event in one transaction.
9. **Output check**: the payload must match the tool's declared schema, or it is withheld.
10. **Audit**: metadata only, hash-chained; if it cannot be written, nothing is released.

## Confinement and severe violations (ADR-0029, final stabilization)

- Every model, document and image step runs in its own short-lived process: Landlock (read-only
  runtime, one work directory, TCP connect to its one model port), seccomp (TCP sockets only),
  a per-step cgroup (memory, CPU quota, processes) and rlimits. The step checks its own signed
  grant; the gateway keeps sign-in, policy, scheduling, model start and stop, and release.
- A severe violation (a grant the gateway accepted but the step rejected, a step that cannot
  confine itself, a result off its declared schema, an SSRF-shaped egress request) fails closed,
  is recorded with codes only, quarantines its job (no result, files withheld from everyone) and
  raises a critical console alert.

## Jobs and applications

- **Durable jobs** in PostgreSQL with leases, fencing, retries, cancellation, deadlines, fair
  claiming and admission limits. Every attempt needs a signed execution grant, issued after
  re-checking the owner, execution and write policy; running jobs are re-checked every 5 s.
- **Lifecycle** per application: start on demand, health with identity checks (the reviewed
  model, digest or checkpoint), leases, idle stop, memory reservations against the Spark's
  measured unified memory, eviction of idle apps, crash recovery that never adopts leftovers.
- **Planner** (`ask`): Qwen4 proposes a typed plan; deterministic code validates it and runs each
  step through the same gateway checks. The model is never an authority.
- **Workflows**: reviewed templates (bounded graphs) with per-node authorization, labels that
  follow the data, and fallbacks that never see more than their primary.
- **Agents**: reviewed profiles, a turn and time budget, tools called as the owner, and code run
  in an OpenShell sandbox.

## Data that never leaves

Raw records, prompts, embeddings, intermediate values, model artifacts and file contents stay on
the Spark. MCP hosts get released aggregates, yes/no answers, cited excerpts of documents the
person may read, and handles. File contents reach only their owner, in the managed viewer, and
individual HR records only an HR administrator under an HR case grant, there too. With egress
switched on, only L0/L1 text leaves, to five approved feeds' hosts (reads), the owner's own
Telegram chat and a read-only calendar link, through one allowlisted, audited gateway (ADR-0027).

## Package layout

`gateway` (MCP server, tool handlers), `identity`, `policy`, `guard`, `ledger`, `receipts`,
`audit`, `jobs`, `adapters` (lifecycle and application adapters), `sandbox`, `inference`,
`planner`, `workflows`, `agents`, `registry` (capability definitions), `schemas`, `db`
(migrations), `console`, `viewer`, `web` (sign-in, sessions, fail-closed wrapper), `media`,
`vector`, `bench` (PEL-Bench, baselines, the vision set), `runtime` (the aggregate), `synthetic`,
`egress`, `orchestration` (Docker or K3s), `system` (telemetry, alerts, metrics), `forecast`,
`incidents`, `catalog`, `hr`, `budgets`, `workspace` (page API and conversations), `api` (application API),
`knowledge` and `evidence` (graphs), `structured` (caller schemas), `sdk`, `bridge`, `vision`, `lineage`.
