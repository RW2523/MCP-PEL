# ADR-0022: Sandbox backends for agent computation (E3)

Status: Accepted (2026-12-21). The coder profile, this ADR's open question, was approved by the
owner on 2026-12-22 and is specified in ADR-0023.

## Context

Agents compute over values MCP-PEL gives them by running short, model-written Python
(`AgentProfile` tool `compute`, ADR-0017). Today that code runs only in NVIDIA OpenShell 0.1.12.
OpenShell provides:
- Landlock;
- a fixed UID with no capabilities;
- no network;
- process, memory and time caps.

It is proven by nine device tests. MCP-PEL also has its own unprivileged confinement for job
executors (ADR-0010). It combines Landlock, seccomp (no sockets) and rlimits, with no daemon and
no container. The extended requirements (section 7) ask for:
- a common backend interface;
- task-specific policies;
- a measured comparison to decide where OpenShell is the default;
- a coding agent with a workspace.

## Decision

1. **One interface, `SandboxBackend`**, is the existing `Sandbox` protocol the agent runner
   already uses (`healthy`, `reap`, `run(code, inputs, timeout_seconds, should_cancel)`,
   returning `ComputeResult`). It has two implementations:
   - `OpenShellSandbox`, unchanged;
   - `ConfinedSandbox`: a fresh process per computation under `pel_core.sandbox.confine`, with
     an empty environment, an owner-only temporary directory as the only writable place, a new
     session, and a wall-clock kill of the whole process group.

   Both take the same inputs and return the same bounded JSON. Their output is untrusted data.
2. **Limits are per task and default deny.** Each reviewed agent profile sets its computation's
   time (`compute_timeout_seconds`, 1–60 s) and memory (`compute_memory_mib`, 128–1024 MiB,
   default 256). Both backends enforce them: OpenShell through `--memory`; the confined backend
   through `MemoryMax` in its systemd scope and an address-space rlimit. The other limits are
   fixed and the same for every task:
   - no network at all;
   - writes to scratch only;
   - 64 processes;
   - no credentials.

   A profile that names any other field, such as network, hosts, mounts or packages, is refused
   at load. A network allowlist would open an egress path, which needs the egress-gateway ADR
   first (E5b).
3. **The backend is server configuration** (`PEL_AGENT_SANDBOX=openshell|confined`, default
   openshell), never a caller or model choice. If agents are enabled and the configured backend
   is not healthy, the gateway refuses to start. It never falls back to another backend.
4. **One boundary suite** runs against both backends: the nine OpenShell device tests,
   generalised. These are no network route, no outside names, no credentials or host files,
   writes only to scratch, and the process, memory and time caps, plus nothing left behind.
   Where a backend enforces a boundary differently, the test asserts the boundary, not the
   mechanism. For example, the memory cap shows up as `exit_137` under OpenShell and as a
   `MemoryError` or the same exit under rlimits.
5. **Measured, then chosen.** Start time, run overhead and the boundary results for both go in
   `docs/BENCHMARKS.md`. The default stays OpenShell unless the measurements and the suite show
   the confined backend is as strong for this workload.

## Results (2026-12-21, this Spark)

- **Boundary suite.** The suite (`tests/sandbox_boundary.py`, 10 checks) passes on both
  backends on the device: `tests/spark/test_e3_boundary_device.py`, 20/20. The confined
  backend also passes it in the regular test tier, plus failure-path tests:
  - a confinement failure never runs the code;
  - a process that ends with no output is never a result;
  - cancellation;
  - caps without a systemd scope.

  The original OpenShell device tests (9) and the agent device test with the real planner still
  pass.
- **Cost per computation** (`tools/measure_sandboxes.py`): OpenShell median 1.57 s; confined
  0.08 s, about 20 times less.
- **Strength.** OpenShell isolates more: a container with its own filesystem and UID 1500 around
  Landlock. The confined backend runs as the host user and relies on Landlock, seccomp and
  rlimits alone; a kernel flaw in those would reach that user's files. **The default stays
  OpenShell.** Switching is the owner's decision, made by setting `PEL_AGENT_SANDBOX=confined`.

## Open question for the owner (resolved 2026-12-22: ADR-0023)

A "coder" profile (`start_coding_session`) would let an agent write and run code across several
steps in a workspace that persists for the session. Today's `compute` runs one short function
over given values. CLAUDE.md invariant 5 forbids exposing code execution, except through
registered, reviewed capabilities. A coding session is a much larger execution surface: files
that persist across steps, longer runs, and possibly packages. It needs an explicit decision on:
- the workspace contents and their lifetime;
- whether any packages may be installed (default: no);
- whether results may leave as files or only as reviewed artifacts.

## Consequences

- Agents can run where OpenShell's gateway is not running, with the same boundary tests.
- Adding network to any sandbox stays blocked on E5b's egress design.
