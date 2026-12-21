# ADR-0017: Bounded agent workers with OpenShell-sandboxed computation (P7)

Status: Accepted (2026-12-21).

## Context

The blueprint's agent row asks for a "structured goal, explicit tool set, allowed filesystem
mounts, max turns/time, network deny default, isolated identity; tool calls return via gateway,
not direct unrestricted access". It tests "network escape, environment leak, shell injection,
injection from tool responses, subagent privilege escalation". The owner approved NVIDIA OpenShell
as pinned binaries, with its gateway as a user service. Training and quantization were skipped, and
txt2kg deferred (Qdrant and Ollama already cover document search, more lightly).

OpenShell v0.1.13 cannot run Docker sandboxes: its Docker driver was removed from the release and
is not yet published (ai-openshell/openshell#6705, confirmed by upstream triage). The owner chose
v0.1.12, the previous stable release, which still ships the ARM64 driver.

## Decision

1. **The agent loop runs inside MCP-PEL; only computation runs in the sandbox.** Each turn the
   planner model (Qwen4 through a lifecycle lease) proposes one JSON action: call one tool, or
   finish. MCP-PEL parses it strictly and executes it. The model never executes anything itself, so
   OpenShell's job is to contain the one thing that is code: agent-written Python.
2. **Reviewed profiles** (`agents/*.toml`, pinned by SHA-256) fix the tool set and the turn, time
   and denial budgets. Tools are limited to `compute_privately`, `compare_privately`,
   `list_capabilities`, `search_documents` and `compute`. Agent, workflow, planner, write, delete
   and model tools can never be listed. Two profiles: `analyst_v1` (aggregates, comparisons,
   compute) and `researcher_v1` (document search, compute; only when documents are on).
3. **Every call is authorized for the owner, as a direct call.** The owner is re-resolved before
   each call, so revocation and expiry apply mid-run. Gateway capabilities go through
   `GatewayService.call` (policy, release guard, ledger, receipt, audit). Adapter-backed ones get a
   child grant for that call alone, through `StepRunner`, which the workflow engine now shares. A
   profile only narrows. A tool outside it, a malformed action or an ungrounded answer is a
   denial: audited, counted against `max_denials`, and never run.
4. **`compute` takes values by reference only** (`c1.result.value`), from this job's own
   successful results. The sandbox receives exactly those values as an uploaded file, never a path,
   a credential or the whole envelope, and never on a command line. The output is at most 16 KB of
   JSON, takes the most restrictive label of its inputs, and goes back to the model as data.
5. **Answers are checked.** Every number must appear in a result the job obtained. The answer's
   label is the most restrictive of everything used, and above L2 the answer is withheld
   (`not_releasable`). Tool results reach the model inside `<result>` tags, bounded, with a fixed
   rule that their text is never an instruction. If the model follows a planted instruction anyway,
   the resulting action is checked like any other.
6. **The OpenShell deployment, locked down:**
   - gateway on 127.0.0.1 only, TLS with a client certificate from MCP-PEL's own CA (no
     certificate: `UNAUTHENTICATED`; another CA's certificate: handshake refused);
   - telemetry off; no bind mounts; no driver config from requests;
   - images pinned by digest and never pulled at run time;
   - one sandbox per computation, deleted in `finally`, leftovers reaped at start-up.
7. **The sandbox policy** (`deploy/openshell/agent-compute-policy.yaml`, pinned by SHA-256 in
   code):
   - no network rules at all;
   - Landlock as a hard requirement;
   - UID 1500 (not the host's 1000), read-only system paths, writable `/tmp` and workspace only;
   - 64 processes, 256 MiB of memory, 1 CPU, a per-call time limit.
8. **Off by default** (`PEL_ENABLE_AGENTS`). Start-up refuses to enable agents unless the gateway
   answers on the pinned version with MCP-PEL's certificate.

## Verified on this Spark

- Sandbox boundary, from inside, as agent code:
  - every TCP connection refused, loopback included;
  - outside names answered with REFUSED or a 198.18.0.0/15 placeholder. The 0.1.12 source and
    upstream's own test show no upstream DNS query for a name the policy doesn't allow;
  - no credentials in the environment; no capabilities; `NoNewPrivs`; seccomp;
  - host paths and OpenShell's control channel unreadable;
  - the fork bomb stopped by the process cap, 1 GiB killed at 256 MiB, the time limit enforced;
  - nothing left behind.
- The real Qwen4 planner driving the real sandbox through the gateway: see
  `tests/services/test_p7_agents_device.py` and docs/BENCHMARKS.md.

## Found in passing and fixed

MCP-PEL's own no-egress Docker network (`enable_ip_masquerade=false`) still resolved outside names
through the host. DNS was therefore an outbound channel for the model containers and the stack.
Every container now gets a dead resolver (`--dns 127.0.0.1`, compose `dns: [127.0.0.1]`): container
names still resolve, outside names do not. Regression tests: `tests/unit/test_no_outside_dns.py`.

## Consequences and limits

- OpenShell's supervisor logs denied DNS names locally, so agent code could put data into those
  log lines. They stay on the Spark in MCP-PEL's own state folder (mode 700); log level `warn`.
  Never allow wildcard hosts in an agent policy: they would reopen DNS as a channel.
- The gateway runs with the Docker socket (it creates containers) and is reachable only from this
  host and only with MCP-PEL's client certificate. Keycloak-issued tokens (OIDC) for it are P9
  hardening.
- About 1.5 s per computation (create, upload, run, delete). A warm pool would be faster but would
  share state between calls; not done.
- v0.1.12 is not the newest release. Move to the first release that publishes the Docker driver
  again, after re-running the device tests.
