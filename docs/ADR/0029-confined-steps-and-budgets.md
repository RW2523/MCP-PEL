# ADR-0029: Confined adapter steps and workload budgets (final stabilization)

Status: Accepted (2026-12-22, owner). See "As built and verified" for the device evidence.

## Context

The end-to-end read of 2026-12-22 found that the documentation overstated isolation. It said
every job runs in a separate isolated executor. In fact only the test job did: every model,
document and image job ran inside the gateway process and talked to the model servers itself. The
model servers themselves were already hardened containers.

The owner asked for real isolation. The gateway keeps authentication, authorization, scheduling
and result release; workloads run in isolated processes with resource limits and narrowly scoped
permissions. Anything that stays in-process must be documented and justified.

The owner first chose "one confined worker process". Designing it showed it would need two new
IPC channels:

- live camera frames exist only in the gateway's memory, by design, so they are never stored;
- only one process may control the model servers (the single-controller lock).

The owner then chose a **confined process per job step**.

## Decision

### Confined adapter steps

Every call to an adapter's `execute` runs in `pel_core.sandbox.adapter_executor`, started by
`IsolatedAdapter`. That covers each chat, embedding, image generation and planner turn, whether
from a job, a workflow step, an agent turn or a live-vision frame. `execute` is the only place a
job talks to a model server.

The step is started:

- with an empty environment, in a new session and a fresh owner-only work directory;
- in its own systemd user scope, with `MemoryMax` (swap off), `CPUQuota` and `TasksMax`.

Before it reads any input it confines itself:

- **Landlock:** read the Python runtime and MCP-PEL's code; write its work directory; TCP connect
  only to its application's one port, and no bind.
- **seccomp:** `socket()` only for IPv4 or IPv6 stream sockets. That rules out UNIX sockets (so
  not the Docker socket), UDP (so no DNS) and raw sockets. ptrace, bpf, io_uring, mounts,
  namespaces and the rest of the existing deny list stay denied.
- **rlimits:** address space, CPU time, file size (64 MiB) and open files.

It then checks the signed execution grant itself: signature, time window, and that the grant's
capability may use this application. It runs the one operation and returns one bounded JSON
object. It holds no database credential, token or key.

What stays where:

- Refusal codes are unchanged, so handlers, tests and audit behave as before.
- Cancellation and revocation (the worker's 5 s re-check) kill the step's process group.
- Recovery and audit stay in the gateway, unchanged.
- The control plane stays in the gateway: `start`, `stop` and `health` of each application, under
  its single controller. So do authorization, scheduling, reservations, result validation and
  release.

**Trusted in-process code, justified.** These remain in the gateway process:

- the job workers' orchestration: owner re-resolution, grants, leases, retries;
- the lifecycle manager, which runs the reviewed Docker or K3s profiles;
- the egress client, so allowlist and audit sit in one module;
- the workflow and agent engines;
- the live-vision frame slots, which are memory-only by design.

They are MCP-PEL's own reviewed code. They call loopback services through typed operations and
bounded responses, and parse untrusted content only in pure Python with size limits. Content that
needs a real parser goes to the confined sandbox: `.pptx` decks, RSS and Atom feeds, and ICS
calendars. Agent code goes to OpenShell or the confined backend.

**Residual risk.** Landlock restricts ports, not addresses. A step that was taken over could
connect to its model's port number on another host. Its own code is MCP-PEL's adapter, not
caller code, and it holds nothing to send but its own request. A host firewall rule limiting the
user's connections to those ports to loopback would close this. It is recorded as a later owner
step, because it needs root.

**Stand-ins.** The wrapper applies only to the three reviewed adapters without a test transport.
Service tests with `httpx2.MockTransport` stand-ins stay in-process, because a mock cannot cross a
process boundary. Device tests use real adapters and run confined.

### Workload budgets (`pel_core.budgets`)

Every budget names how it is enforced:

- **hard:** the kernel or the runtime enforces it;
- **admission:** refused or queued before the work starts;
- **scheduling:** controls when work runs;
- **estimate:** a figure for planning, not a limit.

| Resource | Hard | Admission / scheduling |
|---|---|---|
| Memory | step `MemoryMax`, `RLIMIT_AS`; container `--memory`; Kubernetes `limits.memory` | unified-memory reservations in the ledger, against measured `MemAvailable` |
| CPU | step `CPUQuota`, `RLIMIT_CPU`; container `--cpus`; Kubernetes `limits.cpu` | pool concurrency |
| GPU | **none**: the GB10 has no MIG or memory partitioning | reservation before a model starts; GPU pools run one job at a time; K3s time-slices into 4 shares |
| Disk | artifact quotas; tmpfs and `emptyDir` sizes; `RLIMIT_FSIZE` | **new:** `DiskGuard`, which refuses new jobs and artifacts below `PEL_MIN_FREE_DISK_MIB` (20 GiB) free on the data disk |
| Time | wall-clock kill of the process group; `RLIMIT_CPU` | job timeouts and leases |
| Concurrency | — | pool workers and `max_running`; per-user and per-tenant limits; `max_queued` |
| Network | step: one TCP port; sandbox: none; containers: no NAT, dead resolver; K3s: default-deny plus host guard | egress allowlist, effect permit and approvals |

The console shows this table (`GET /api/v1/orchestrator/metrics` and the Resource budgets panel).
`/metrics` exports the measured side.

## Consequences

- **Start cost.** Each step starts a Python process: about 0.1–0.3 s, measured in
  `docs/BENCHMARKS.md`. That is small next to model calls of seconds or minutes. For live vision it
  is per frame, so the frame rate is re-measured.
- **Docs now true.** "Jobs run isolated" is true for every model, document and image step, not
  only the test job. The P3.7 and P6.2 rows were corrected.
- **GPU limits stay soft.** No GPU budget is hard; the hardware has no partitioning. Admission and
  scheduling are the limits, and the docs say so.

## As built and verified

On this Spark (GB10, Landlock ABI 7, systemd user scopes), final revision `c999e1f`:

- `make spark-smoke` 71/71 with every model, document and image step confined: Ollama text
  (cold 96.8 s, warm 1.1 s), vLLM planner, the Qwen3.6 fallback, ComfyUI images (14 s),
  `analyze_image` (110 s cold), live vision (1.11 s median per frame), documents, agents and the
  coder (`docs/BENCHMARKS.md`, "Final stabilization").
- Boundary: a step reaches its one model port and nothing else (PostgreSQL, Keycloak, Qdrant, the
  LAN and the internet refused by Landlock; UDP, Unix and raw sockets refused by seccomp), cannot
  read the operator folder or write the home folder, and cannot start a shell
  (`tests/unit/test_isolated_steps.py`).
- Budgets: a memory cap stops the step; a 50 % CPU quota gives 1.75 s of CPU in 3 s; 16 steps, 8
  at a time, stay within their caps and none is left (`tests/spark/test_final_budgets_device.py`).

Changed by the final remediation (2026-12-23, ADR-0032):

- a cancel first asks the step to stop (SIGTERM, 10 s), so the adapter undoes its own work
  (ComfyUI removes its prompt) before the group is killed;
- every step dies with the gateway (`PR_SET_PDEATHSIG`) and refuses to start if the gateway is
  already gone; a gateway taking control ends leftover steps and removes their scratch folders;
- without systemd user scopes the gateway refuses to start and a step refuses to run
  (`isolation_unavailable`): the caps are never silently dropped. `PEL_ISOLATE_ADAPTER_STEPS=false`
  is refused in real mode.
