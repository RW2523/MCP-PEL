# ADR-0004: Identity provider and token model

Status: Accepted by the owner on 2026-12-20 (decision D4: Keycloak; no existing identity
provider to reuse). Being implemented in P2.

## Context

Identity must be resolved by the server from verified credentials: user, tenant, roles, device,
client, agent delegation, purpose, recipient and time window. Nothing a caller or a model says
about who they are is authoritative. The pinned MCP revision's authorization rules require an
OAuth-compatible flow with audience-bound tokens.

## Accepted now

- `TrustedContext` is the only representation of identity inside the system. Only
  `pel_core.identity` constructs it.
- A test identity exists for P1 only. It is enabled by `PEL_ENABLE_TEST_IDENTITY` and the process
  refuses to start if that is set while `PEL_MODE` is `real` (the default). Covered by tests.

## Proposed for P2

- Keycloak in a pinned arm64 container as the identity provider, unless the owner already runs an
  OAuth 2.1 provider to reuse.
- Short-lived access tokens validated for issuer, audience/resource, expiry, signature and
  registered client on every request. No tokens in query strings or logs.
- The caller's token is never forwarded to a backend. Workers receive a separate short-lived
  execution grant bound to one job.
- Device and client enrolment, grants (purpose, scope, window, recipient) and revocation live in
  the server's own registry, checked on every call and again at release.

## As built in P1 (test mode only)

`pel_core.identity.dev.DevIdentityProvider` stands in for the identity provider. It holds five
fixed synthetic principals, issues a random token per process start, keeps only SHA-256 digests,
and maps a presented token to a `TrustedContext` that the server builds. It refuses to load unless
`PEL_MODE=test` and `PEL_ENABLE_TEST_IDENTITY=true`, and it checks the mode itself rather than
trusting `Settings` alone. The tokens are opaque, not audience-bound and not device-bound, so this
is not an authentication system; it exists to prove that the gateway takes identity from the
credential and from nowhere else. `device_enrolled` is a field of the synthetic principal.

## As built in P2

Keycloak 26.8.3, realm `mcp-pel`, 5-minute RS256 access tokens. The `mcp-pel` client scope adds the
gateway's resource URI to `aud`; no other client scope does. `JwtVerifier` enforces issuer,
audience, `typ: Bearer`, the `mcp-pel` scope, a 15-minute maximum lifetime and the injected clock,
and accepts only RS256 signing keys of 2048 bits or more. `RegistryIdentityResolver` takes tenant,
roles, device enrolment, recipient profile, the active grant and delegation from the registry,
never from token claims. A client must belong to the user's tenant; an agent client must carry a
service account and a person must use a device client. The issuer's session id is replaced by an
opaque `sess-` digest. The SDK's own resource check is on as a second audience check.

## Consequences

An identity provider is one more service to run, pin and back up. Pulling its image needs operator
approval.
