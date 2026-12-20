# Threat model

Status: skeleton written in P0. Each phase fills in the controls it implements and the tests that
prove them. The authoritative source for requirements is blueprint section 16.

## What is being protected

Private data on the Spark and everything derived from it: records, prompts, intermediate values,
embeddings, model checkpoints, generated artifacts, and the fact that particular items exist.

## Trusted computing base

These are assumed correct. If one is compromised, the guarantees below do not hold.

- DGX OS, kernel, GPU driver and the container runtime
- The MCP-PEL gateway, policy engine, release guard and audit service
- The identity provider and the server's own identity and grant registry
- PostgreSQL and the storage it uses
- Signing-key storage
- Operators with administrative access to the Spark

## Not trusted

- The MCP host and whatever model it uses. Assume every byte sent to an unmanaged host may be
  forwarded to a cloud service, stored and shown to others.
- Tool arguments, prompt text and any claim a caller makes about identity, role, purpose or
  destination.
- Plans or tool names produced by a model.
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
| Caller-supplied identity | Server-resolved `TrustedContext` only; identity fields in arguments are rejected | P1/P2 | Implemented, tested with a test-mode identity; real identity planned |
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
| Cross-user job or artifact access | Policy check per call, then owner, tenant and agent scoping; another person's job answers like a missing one | P3 | Jobs and artifact store: implemented, service-tested; no MCP artifact access yet |
| Worker compromise | Per-attempt signed execution grants; executor confined by Landlock, seccomp and rlimits: no network, no sockets, no program execution, no secrets readable (ADR-0010) | P3 | Implemented, tested on this Spark; cgroup caps planned |
| Backend reached directly | Backends bound to loopback or private networks only | P4 | Planned |
| Prompt injection through content | Deterministic checks independent of any model | P5 | Planned |
| Permission growth during a workflow | Authorization at every step; child grants intersect parent | P6 | Planned |
| Memory exhaustion | Reservations with accounting plus live `MemAvailable` check, expiry reclaim | P3/P4 | Implemented with mock figures; real measurements in P4 |

## Limits that will remain

- Data already released cannot be recalled. Revocation stops future access only.
- A person who is shown data can copy it.
- Free-form model output cannot be proven free of leakage. High-assurance releases use fixed,
  typed forms.
- Minimum group sizes and query budgets are heuristics. They are not differential privacy.
- Local execution is not computation on encrypted data. Data is plaintext in memory on the Spark.
- Timing and hardware side channels are out of scope.
- A compromised kernel, driver, administrator or trusted component defeats these controls.
- Passing a finite test suite is evidence, not proof, of the absence of leaks.
