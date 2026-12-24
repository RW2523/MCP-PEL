# ADR-0009: Gateway request pipeline and enforcement order

Status: Accepted (P1)

## Context

Security invariant 2 requires authorization at discovery and at every direct call, and invariant 4
requires deterministic validation of everything that enters and leaves. The order of those steps
decides what a caller can learn from a refusal, so the order is recorded here.

## Decision

Every `tools/call` goes through `GatewayService.call` in this order. A failure at any step ends
the request with one fixed error code and no detail.

| Step | Check | Failure |
|---|---|---|
| 0 | Transport: bearer token verified, Host and Origin allowed, body within 6 MiB (raised from 64 KiB for images and decks; `MAX_REQUEST_BODY_BYTES`) | HTTP 401 / 421 / 403 / 413 |
| 1 | Identity resolved on the server from the credential, and inside its time window | `UNAUTHORIZED` |
| 2 | Tool name is a registered capability **and** `allow_execution` permits it | `POLICY_DENIED` |
| 3 | Arguments are at most 2 KiB and parse into the closed input model | `INVALID_SCHEMA` |
| 4 | `authorize_read` for the resource and operation | `POLICY_DENIED` |
| 5 | `allow_release` for the resource and format | `RELEASE_DENIED` |
| 6 | The private computation runs, scoped to the tenant from the identity | `INTERNAL_ERROR` |
| 7 | Release guard: decision still valid now, format and fields in the contract, cohort at or above the floor | `RELEASE_DENIED` |
| 8 | The audit record is written | `INTERNAL_ERROR` |
| 9 | The approved payload is returned | — |

Rules that follow from the order:

- **A hidden tool and a non-existent tool are the same answer.** Step 2 covers both, and it runs
  before step 3, so the caller cannot use schema errors to learn whether a tool exists.
- **Nothing is computed for an output that could never be released.** Step 5 precedes step 6.
- **A decision made before a slow computation is re-checked after it.** Step 7 compares the
  decision's expiry with the clock again; a decision never outlives the grant.
- **No audit record, no release.** If step 8 fails, the caller gets `INTERNAL_ERROR`.
- **`tools/list` uses the same policy check as step 2** and returns an empty list on any failure.
- The tenant, user, role and purpose come only from the identity. The input model has no such
  fields and rejects unknown ones.
- Results and errors use the same envelope shape on the wire: an MCP tool result whose text
  content is the JSON of its structured content. Errors set `isError`.
- The transport-level 401 is the `UNAUTHORIZED` outcome for a missing or bad credential; it is an
  HTTP challenge, not a tool result, because no identity exists to address a tool result to.

## Consequences

Adding a capability means adding a registry entry, a typed input model, a handler and policy
rules; there is no generic pass-through. The service takes its clock, policy engine, store, guard
and audit sink as constructor arguments, so each is replaced by a real implementation in P2
without changing this order.
