# ADR-0035: W1 workspace foundation

Status: Accepted (2026-12-24). Requirements: `docs/WORKSPACE_REQUIREMENTS.md` (W1, sections 12,
13, 18); progress: `docs/PRODUCT_ROADMAP.md`. Owner decision (2026-12-24): Tailwind CSS
(`tailwindcss`, `@tailwindcss/vite` 4.3.5) and MCP-PEL's own PWA code (no PWA plugin).

## Context

The workspace is a browser app for people: conversations (W2), knowledge (W3), agents (W4),
mobile (W5) come later and all sit on it. W1 is its foundation: sign-in, sessions, navigation,
connection status, capability and model discovery, preferences, role-specific screens, device and
session management, private access over the tailnet. It must not become a second execution or
security platform.

## Decisions

1. **Where it runs.** In the gateway process, mounted at `/workspace` like the managed viewer
   (`PEL_ENABLE_WORKSPACE`, off by default). It is served wherever the gateway is: loopback and
   the existing tailnet name (no new port; one more `tailscale serve` path, `/workspace`, owner
   approved 2026-12-24). The console stays loopback-only.
2. **Sign-in.** Its own confidential Keycloak client `pel-workspace` (code flow with PKCE S256,
   audience and scope `pel-workspace`), its own cookies (HttpOnly, SameSite=Strict, Secure over
   https), the viewer's `HostSignIn` and server-side `SessionStore` (tokens never reach the
   browser; every request re-verifies the token and resolves the identity from the registry, so
   revocation and role changes apply at once). A separate sign-in per address.
3. **Same policies as MCP.** The workspace client is an enrolled device in the registry with the
   `external_safe` recipient profile: a person sees and may use in the workspace exactly the tools
   they may use from an MCP host, decided by Cedar on `GatewayService`. Raw file content stays in
   the managed viewer. Every tool answer the workspace shows comes from `GatewayService.call`
   (discovery from `visible_capabilities`): validated, audited, released by the same guard.
4. **Who may open it.** A Cedar action `use_workspace` (policy `workspace_v1`): the data roles
   (financial_analyst, employee, hr_admin, developer). Not agents (they use MCP), not the operator
   role (admin and data authority stay apart).
5. **The workspace's own state.** Preferences (theme, default text preference, reduced motion) in
   `pel.user_preferences` (migration 0028), closed columns, one row per person, written only with
   CSRF and an allowed Origin, audited. Sessions are listed by a separate random handle (never the
   cookie value); a person can end one of their own sessions or all others. Device enrolment stays
   with the owner's scripts (roadmap); the workspace shows the device its sessions use.
6. **API.** `/workspace/api/v1/...` JSON, versioned by path, `Cache-Control: no-store`, a fixed
   error shape (`{"error": code}`), a per-session rate limit (429), CSRF and Origin on writes,
   documented in `docs/WORKSPACE_API.md`.
7. **Front end.** A third page of the existing Vite build (`console/workspace.html`, React 19,
   TypeScript, Tailwind via `@tailwindcss/vite` imported only by the workspace's CSS, so the
   console's and viewer's styles do not change). Light, dark and system themes; keyboard and
   screen-reader navigation; responsive (side navigation on wide screens, bottom bar on phones).
   CSP stays `'self'` only (no inline scripts or styles).
8. **PWA, MCP-PEL's own.** A web app manifest and a service worker of about a hundred lines,
   scoped to `/workspace/`: it caches the hashed static assets and the page shell only, never an
   API answer, a sign-in route or anything private; an offline visit shows the shell and says
   "offline". Installation is optional.

## Consequences

- New: a Keycloak client and its registry row (setup tools), migration 0028, one policy.
- W2-W5 add their screens to this shell and their endpoints under `/workspace/api/v1/`, each a
  thin layer over `GatewayService`.
- Not in W1: conversations, uploads, agents, camera or microphone, push notifications.
