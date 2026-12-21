# ADR-0018: Operator console and managed viewer (P8)

Status: Accepted (2026-12-21).

## Decision

1. **Admin authority and data authority live in different processes.**
   - **Operator console** (`python -m pel_core.console`, 127.0.0.1:8766): admin authority only,
     through the `pel_console` database role (migrations 0010 and 0011). It reads the registry,
     job metadata by column (never `request` or `result`), app state, reservations and the audit
     chain. It writes only the decision columns of a pending approval, plus its own audit events.
     It has nothing on finance data, the ledger, receipts or artifacts.
   - **Managed viewer**: in the gateway, which already holds data authority, under `/viewer`
     (`PEL_ENABLE_VIEWER`). It shows a person their own artifacts and nothing else.
   - **The MCP gateway** never holds approval authority: its role still cannot write a decision.
2. **Roles are kept apart by the policy loader, not by convention.**
   - `console_*` actions may be permitted to `pel_operator` alone, and that role to nothing else.
   - An artifact-access permit may name only `view_artifact` for the `managed_viewer` recipient.
   - Any other policy fails the load and the gateway does not start. Synthetic `operator-a` holds
     `pel_operator` only.
3. **Each web app has its own Keycloak client, audience and scope** (`pel-console`,
   `pel-viewer`). None is the gateway's, so no token works for more than one of the three.
   Sign-in is the authorization code flow with PKCE (S256) through a confidential client.
   - **Tokens never reach the browser.** Sessions live on the server, found by a random cookie
     that is HttpOnly and SameSite=Strict. A Lax state cookie, limited to the callback path,
     binds the callback to the browser that started the sign-in.
   - **On every request:** an expired access token is refreshed; refresh tokens are bound to
     their client by Keycloak. The token is verified for this app's own audience and scope, and
     the identity re-resolved from the registry, so role changes and revocation apply at once.
   - **Writes** need the session's CSRF token in a header and the app's own Origin.
   - **Lifetimes:** idle 15 minutes, absolute 8 hours. Sessions live in memory, so a restart signs
     everyone out.
4. **Every API call is authorized through Cedar** for the signed-in person, scoped to their
   tenant, and refusals are audited.
   - **Approvals:** a pending, unexpired request of the operator's own tenant, never their own.
     Decisions are audited.
   - **Policy playground:** evaluates a hypothetical request in a separate engine. It reads
     nothing and writes nothing (checked: audit, approval and disclosure counts unchanged).
   - **Status:** only measured values, each with the time it was measured.
5. **The managed viewer** is where raw artifact content reaches a person, and nowhere else.
   Blueprint 9.4: never an MCP host, so never a model.
   - **Checks on each read:** session, registry identity, Cedar `allow_artifact_access`, and
     ownership in the store (tenant, user, agent, live, digest still matching). Every read is
     audited.
   - **Response:** an exact content type (JSON served as text), `default-src 'none'; sandbox`,
     `nosniff`, `no-store`.
6. **The UI is React and TypeScript** (owner-approved npm packages, exact pins, installed with
   `--ignore-scripts`). It has no inline scripts or styles, so the pages' CSP needs no
   `unsafe-inline`. The UI is a convenience, never the control: every test of a UI behaviour also
   calls the API directly as the wrong role, without the CSRF token, or after sign-out.

## Verified

- Database role privileges, on the real PostgreSQL:
  - reads its tables and writes a decision;
  - 11 forbidden operations refused (payload columns, finance, receipts, disclosures, artifacts,
    inserting or using an approval, changing the audit log or roles).
- Console service tests (17): no session; roles; a gateway token refused; metadata only; tenant
  isolation; one decision per request; no self-approval; CSRF and Origin; the playground writes
  nothing; a role removed mid-session; refresh; idle expiry; client-bound refresh; host check.
- Viewer service tests (8): off by default; own content with the right headers, audited; a
  colleague's request indistinguishable from a missing artifact; another tenant refused at
  sign-in; no operator access; no gateway or console token; hostile text served as text;
  deleted and altered files never shown.
- Browser tests (10, real Keycloak sign-in, cached ARM64 Chromium 156):
  - operator: status, approvals and decision, playground, sign-out;
  - CSRF refused; data role refused in the UI and at the API;
  - viewer: own image and text, with no script run;
  - colleague and operator refused; ended session refused;
  - no tokens in browser storage, no readable cookie; strict CSP.
  - Two deliberate breakages were each caught.

## Limits

- **Sessions are in memory,** one process each; a second console process would not share them.
- **Loopback only** until P2.8 (Tailscale HTTPS). Over https the cookies become Secure; the code
  path exists but is not exercised yet.
- **The browser tests run on Chromium 156** (Playwright 1.66 expects 161). Nothing failed, but
  the version gap is recorded in KNOWN_ISSUES.
- **The ID token's nonce is not checked:** the console uses the access token from a loopback
  back-channel exchange bound by PKCE and state, and never reads the ID token.
