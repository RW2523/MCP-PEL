# Threat model

Status: updated through stabilization (2026-12-21). Each control names its phase; the tests that prove the
controls are mapped in [docs/SECURITY_TESTS.md](docs/SECURITY_TESTS.md). The authoritative source
for requirements is blueprint section 16.

## What is being protected

Private data on the Spark and everything derived from it: records, prompts, intermediate values,
embeddings, model checkpoints, generated artifacts, and the fact that particular items exist.

## Trusted computing base

These are assumed correct. If one is compromised, the guarantees below do not hold.

- DGX OS, kernel, GPU driver and the container runtime
- The MCP-PEL gateway, policy engine, release guard and audit service
- The identity provider and the server's own identity and grant registry
- PostgreSQL and the storage it uses
- Keycloak (MCP-PEL's own instance), as the issuer of every credential
- Signing-key and backup-key storage (owner-only files in `~/.config/mcp-pel`)
- The OpenShell gateway and supervisor (they hold the Docker socket to create sandboxes)
- The operator console process (admin authority) and the people with the `pel_operator` role
- Operators with administrative access to the Spark

## Not trusted

- The MCP host and whatever model it uses. Assume every byte sent to an unmanaged host may be
  forwarded to a cloud service, stored and shown to others.
- Tool arguments, prompt text and any claim a caller makes about identity, role, purpose or
  destination.
- Plans, tool names, actions, code and text produced by any model, local ones included: the
  planner, the vision model and agent workers are inputs to deterministic checks, never authority.
- Code an agent writes: it runs only in an OpenShell sandbox with no network and no credentials.
- The browser: the console and viewer pages are conveniences; every action is re-checked at the
  API, and no token ever reaches the page.
- Documents, images, retrieved text and tool output. They may contain instructions; they are data.
- Application and worker output, including any claim a worker makes about its own permissions.

## Attacker capabilities considered

- A valid but under-privileged user or agent probing for more than their grant.
- A caller with an expired, revoked, replayed or wrong-audience credential.
- A caller issuing many related queries to reconstruct individual records.
- Content inside private documents or media that tries to redirect a model.
- A compromised or buggy worker application.
- A network observer on the path between the Mac and the Spark.

## Threats and controls

| Threat | Control | Phase | State |
|---|---|---|---|
| Test shortcut active in production | Default mode is `real`; process refuses to start with a test flag in real mode | P0 | Implemented, tested |
| Unknown or injected fields reach a decision | All contracts reject unknown fields and do not coerce types | P0 | Implemented, tested |
| Errors disclose internals or data | Closed error codes with fixed messages; no free-text field | P0 | Implemented, tested |
| Open-ended tool input | Capability schemas must forbid unknown properties at every level | P0 | Implemented, tested |
| Secrets or private files committed | `.gitignore`, repository test, secret scan | P0 | Implemented, tested |
| Unauthorized call or discovery | Default-deny policy at discovery and at every call; a hidden tool answers exactly like a missing one | P1 | Implemented, tested (test-mode policy) |
| Caller-supplied identity | Server-resolved `TrustedContext` only; identity fields in arguments are rejected | P1/P2 | Implemented, tested (test-mode identity in P1; Keycloak and the registry since P2) |
| Raw record export | Closed operation list, one constant SQL statement, release guard | P1 | Implemented, tested |
| Small-cohort aggregate | Minimum group size of 10, checked before the value is derived | P1 | Implemented, tested |
| Injection through tool arguments | Size limit, closed non-coercing input model, values bound not interpolated | P1 | Implemented, tested |
| Errors or logs disclose data | Handlers never raise; only exception types are logged; audit events have no payload field | P1 | Implemented, tested with a canary scan |
| DNS rebinding or cross-origin browser request | Loopback bind; Host and Origin validation by the SDK | P1 | Implemented, tested |
| Unused protocol surface | Tools only; resources, prompts, sampling, logging answer `Method not found` | P1 | Implemented, tested |
| Decision goes stale during a slow computation | Decision expiry re-checked at release; never outlives the grant | P1 | Implemented, tested |
| Misconfiguration silently ignored | Unknown `PEL_*` variables and incomplete test configuration refuse to start | P1 | Implemented, tested |
| Credential theft, replay, stale grants | 5-minute audience-bound tokens; grant, client and user revocation checked per request and inside the release transaction | P2 | Implemented, service-tested; tokens not yet device-bound |
| Repeated-query reconstruction | Ledger: budget per grant, tenant-wide differencing, atomic reserve under locks | P2 | Implemented, service-tested (heuristic, not differential privacy) |
| Tampered receipt or audit record | Ed25519 receipts, hash-chained append-only audit | P2 | Implemented, service-tested |
| Cross-user job or artifact access | Policy check per call, then owner, tenant and agent scoping; another person's job answers like a missing one | P3, P5.1, P8 | Implemented, service-tested; MCP artifact tools since P5.1, raw content only in the managed viewer since P8 |
| Worker compromise | Per-attempt signed execution grants; executor confined by Landlock, seccomp and rlimits: no network, no sockets, no program execution, no secrets readable (ADR-0010). Since final stabilization every model, document and image step runs in its own confined process that may connect only to its one model port, checks its own grant, and runs under a per-step cgroup (ADR-0029) | P3, P6.2, final | Implemented, tested on this Spark (real Landlock and seccomp; kernel budgets device-verified) |
| Severe violation goes unnoticed | A grant the gateway accepted but a step rejected, a step that cannot confine itself, a result off its schema, or an SSRF-shaped egress request: fail closed, recorded with codes only, the job quarantined (no result, files withheld), a critical console alert | Final | Implemented, service-tested |
| Data out through the internet | Egress off by default; one allowlisted, audited gateway; exact feed addresses; public addresses only, checked after resolution; no redirects off the destination; only L0/L1 text out, only to the owner's own Telegram chat; exact-content or standing approvals (ADR-0027) | E5b | Implemented, service-tested; Telegram device-verified |
| Individual HR records | Viewer only, `hr_admin` only, an active `hr_case` grant, own tenant, every view audited; never an MCP tool; the loader refuses any other permit; its own database role (ADR-0031) | Final | Implemented, service- and browser-tested |
| Orchestrated mode widens the surface | K3s on loopback, extras off, an admission policy every pod must pass, default-deny network policy, two narrow identities, local images only, not started at boot (ADR-0028) | E6 | Implemented, device-verified (escape probes refused) |
| Backend reached directly | Every model app and service listens on 127.0.0.1 only; app containers sit on networks with no outbound route and a dead DNS resolver; adapters accept only loopback URLs and never follow redirects | P4, P7 | Implemented, device-verified |
| Prompt injection through content | Untrusted text reaches models only as quoted data; plans and actions are validated against closed schemas and the caller's permissions; numbers in answers must trace to released values; citations must match retrieved passages; labels L3+ are never shown to a model | P4–P7 | Implemented, tested (planted instructions in documents, images, tool results) |
| Permission growth during a workflow | Authorization at every step; a child grant per adapter step; denial is final; fallbacks see no more data than their primary; labels follow the data | P6, P7 | Implemented, service- and device-tested |
| Memory exhaustion | Reservations against measured memory plus a live `MemAvailable` check, expiry reclaim, idle eviction; per-job process and memory caps | P3–P6 | Implemented, device-verified |
| Agent escalation or escape | Reviewed profiles with read-only tools only (no agent, workflow, planner, write or model tools); every call authorized for the owner; turn, time and denial budgets; agent code in an OpenShell sandbox (no network, Landlock, seccomp, no capabilities, UID 1500, process and memory caps) with inputs passed by reference as files | P7 | Implemented; sandbox boundary device-verified (ADR-0017) |
| Data out through DNS | Containers get a dead resolver; OpenShell answers names outside its policy without asking any upstream resolver | P7 | Implemented, device-verified |
| Operator abuse or confused authority | Admin authority (console, separate process and role) and data authority (gateway) never in one process; the policy loader refuses mixed policies; no self-approval; decisions audited | P8 | Implemented, service- and browser-tested (ADR-0018) |
| Browser attacks on the console or viewer | Server-side sessions (HttpOnly, SameSite=Strict cookie), CSRF token and Origin on writes, strict CSP without unsafe-inline, raw content served with `sandbox` CSP and `nosniff`, text rendered as text | P8 | Implemented, browser-tested |
| Raw content reaching a model | Raw artifact bytes only through the managed viewer to a signed-in person (managed_viewer profile), never through an MCP host | P8 | Implemented, service-tested |
| Errors revealing internals during an outage | Any unhandled error becomes a fixed 503; logs carry the error type only | P9 | Implemented, device drill |
| Loss or tampering of state | AES-256-GCM encrypted backups; a restore drill verifies the audit chain, receipts and files | P9 | Implemented, drill passed on this Spark |
| Write without write authority | Every tool that creates, changes or deletes private state needs its own effect permit, checked at discovery, call and every job attempt (ADR-0019) | Stabilization R05 | Implemented, service-tested |
| A result outside its contract | Every tool result is validated against its declared output schema before it leaves; a mismatch is withheld | Stabilization R06 | Implemented, tested |
| A withdrawn signing key still accepted | Keys refresh once a minute even when known | Stabilization (D8) | Implemented, tested |
| Unreviewed model files or checkpoints | Configuration and tokenizer hashes (vLLM), checkpoint SHA-256 (ComfyUI), manifest digests (Ollama) checked before start | P4–P5, R03, R21 | Implemented, tested; Qwen3.6 device-verified with the hardened profile (2026-12-21) |

## Limits that will remain

- Data already released cannot be recalled. Revocation stops future access only.
- A person who is shown data can copy it.
- Free-form model output cannot be proven free of leakage. High-assurance releases use fixed,
  typed forms.
- Minimum group sizes, budgets, differencing checks and yes/no caps are heuristics. They are not
  differential privacy: no noise is added and no privacy-loss bound is claimed. They do not stop
  several people pooling their releases, background knowledge, or changes in the data over time
  (details in docs/LIMITATIONS.md).
- Other local accounts on the Spark are trusted: the model apps on 127.0.0.1 have no
  authentication of their own.
- Local execution is not computation on encrypted data. Data is plaintext in memory on the Spark.
- Data at rest is not encrypted on the reference Spark (plain ext4); only backups are. An encrypted
  volume is required before sensitive data (R37).
- Timing and hardware side channels are out of scope.
- A session ended only in Keycloak leaves an issued access token valid until it expires (at most
  5 minutes); revocation in MCP-PEL's registry applies to the next request.
- Backups are only as safe as the backup key, which sits beside the other secrets on the Spark:
  copy it somewhere else for a real recovery.
- A compromised kernel, driver, administrator or trusted component defeats these controls.
- Passing a finite test suite is evidence, not proof, of the absence of leaks.
