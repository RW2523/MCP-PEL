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

## Consequences

Debugging from the client side is deliberately harder. Operators debug from the audit log.
