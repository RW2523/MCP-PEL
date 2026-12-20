# ADR-0007: Signed receipts and audit log

Status: Accepted for P2. Signing-key location decided by the owner on 2026-12-20: an
owner-only file outside the repository.

## Context

Each release should leave a verifiable record of what was decided and a digest of what was sent.

## Proposed decision

- Receipts are signed with Ed25519 using the `cryptography` library (already present
  transitively at 51.0.1). No custom cryptography.
- The signed bytes are a standard canonical JSON form (RFC 8785). The simpler `stable_json`
  helper in `pel_core.schemas` is for internal digests of our own schemas and fixtures only.
- Every receipt carries a key ID so keys can rotate; old receipts verify against the key that
  signed them. The private key is read from a secret mount, never from settings, the database or
  the repository.
- The audit log stores metadata only (who, what action, which resource ID, decision, time) and is
  hash-chained so an edited or removed row is detectable.
- `pelctl verify-receipt` checks a receipt offline.

## What a receipt does and does not prove

It proves that this server recorded this decision about this digest at this time, and that the
record has not been altered. It does not prove the computation was correct, that the policy was
right, or that the recipient did not copy or forward the result.

## As built in P1

`AuditEvent` records who asked for which registered capability, the outcome, the error and reason
codes, the policy and decision IDs and the release format. It has no field for arguments, results
or tokens, and a requested tool name that is not registered is not stored. Events go to a bounded
in-memory buffer and to the `pel.audit` logger as JSON lines. They are not durable, not chained
and not signed; `receipt_id` in a release is always `null` until P2.

## As built in P2

Receipts: format `mcp-pel-receipt-v1`, Ed25519, canonical JSON (RFC 8785 restricted to ASCII keys
and safe integers), key id `ed25519-<sha256 prefix>`. The body records tenant, user, agent, client,
grant, purpose, recipient profile, capability and adapter versions, policy id, version and hash,
decision ids, release format, the response digest (excluding the receipt id) and the audit-chain
head. Receipt, disclosure event and audit record are written in one transaction. The audit log is
chained with SHA-256 over the previous hash and the canonical event. `pelctl verify-receipt` and
`pelctl verify-audit` check them.

## Consequences

The P2 key is an Ed25519 private key in `~/.config/mcp-pel/keys/`, mode 600, owned by the user
that runs the gateway, outside the repository. Anyone with that account can sign receipts, so
moving the key to a hardware token or secret manager is a P9 task.
