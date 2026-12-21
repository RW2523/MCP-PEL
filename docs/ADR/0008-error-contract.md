# ADR-0008: Error contract

Status: Accepted (P0)

## Context

Errors are an output channel. A stack trace, a backend message, a file path or a policy rule in
an error can disclose exactly what the release guard exists to protect. Callers are untrusted.

## Decision

- Errors returned to a caller are a `SafeError`: a code from a closed set, a fixed sentence looked
  up from that code, and an optional review ID for approvals. There is no free-text field, so no
  code path can put arbitrary text into an error. Covered by tests.
- The codes are the blueprint's eleven (`UNAUTHORIZED`, `POLICY_DENIED`, `APPROVAL_REQUIRED`,
  `NOT_INSTALLED`, `INCOMPATIBLE`, `RESOURCE_QUEUED`, `INVALID_SCHEMA`, `BACKEND_UNHEALTHY`,
  `TIMEOUT`, `CANCELED`, `RELEASE_DENIED`) plus one addition, `INTERNAL_ERROR`, so that an
  unexpected failure has a safe code instead of borrowing a misleading one.
- A tool the caller may not see and a tool that does not exist produce the same response, so an
  error never confirms that something hidden exists.
- Detail for operators goes to the audit log as metadata, tied to a request ID, never to the
  caller.

## As built in P1

Codes in use: `UNAUTHORIZED`, `POLICY_DENIED`, `INVALID_SCHEMA`, `RELEASE_DENIED`,
`INTERNAL_ERROR`. `PelError` carries a code and an internal reason code and has no message
parameter. A missing or invalid credential is answered at the HTTP layer with 401 and a `Bearer`
challenge (ADR-0009). The order in which the codes can occur is fixed by ADR-0009.

## Amendment (P4.3, 2026-12-20): `RESULT_EXPIRED`

Finished jobs' requests and results are erased after the retention period (24 hours by default).
Reading an erased result returns `RESULT_EXPIRED` ("This result is no longer kept."). No existing
code says this truthfully. It is returned only after the ownership check, so it tells no one but
the job's owner that the job exists. The code set is now the blueprint's eleven plus
`INTERNAL_ERROR` and `RESULT_EXPIRED`; the contract test pins it.

## Amendment (E1.3, 2026-12-21): `QUOTA_EXCEEDED`

Storing an artifact past the person's or the store's storage quota (ADR-0020) returns
`QUOTA_EXCEEDED` ("Your storage quota is full. Delete artifacts to store more."). `RESOURCE_QUEUED`
would mislead: waiting frees no storage, deleting does. It is returned only to the person whose
write was refused and names no other person's usage. The code set is now the blueprint's eleven
plus `INTERNAL_ERROR`, `RESULT_EXPIRED` and `QUOTA_EXCEEDED`.

## Consequences

Debugging from the client side is deliberately harder. Operators debug from the audit log.
