# Workspace API (v1)

The private AI workspace's own API (W1, ADR-0035), served by the gateway under
`/workspace/api/v1/` when `PEL_ENABLE_WORKSPACE` is on. It exists for the workspace page in a
person's browser; MCP hosts and other applications use MCP. Every tool answer it returns comes
from the gateway's one authorization path (`GatewayService`), under the same Cedar policies as an
MCP host.

## Authentication

- Browser sign-in through MCP-PEL's Keycloak: OpenID Connect authorization code with PKCE (S256),
  confidential client `pel-workspace`, audience and scope `pel-workspace`. Start at
  `/workspace/auth/login`; Keycloak returns to `/workspace/auth/callback`.
- The server keeps the tokens. The browser holds one cookie, `pel_workspace_session` (HttpOnly,
  SameSite=Strict, Secure over https, path `/workspace/`). Sessions end after 15 minutes idle or
  8 hours, at sign-out (`POST /workspace/auth/logout`), or when the person ends them.
- Every request re-verifies the access token (refreshing it when needed) and resolves the person
  from MCP-PEL's registry, so a revoked device, user or role applies at the next request.
- Separate sign-ins and cookies for the loopback address and the tailnet name.

## Authorization

- The Cedar action `use_workspace` (`policies/workspace_v1.toml`): financial_analyst, employee,
  hr_admin, developer. Agents and the operator role get `403 forbidden`.
- Tool lists and answers: `GatewayService.visible_capabilities` and `GatewayService.call` with the
  person's context (recipient profile `external_safe`).
- Writes (`PUT`, `POST`, `DELETE`) need the session's CSRF token in `X-PEL-CSRF` (from
  `GET session`) and an `Origin` equal to the address the person signed in at.

## Conventions

- JSON bodies and answers; `Cache-Control: no-store` on every answer.
- Errors: `{"error": "<code>"}` with the HTTP status: `sign_in_required` 401, `forbidden` 403,
  `csrf` 403, `not_found` 404, `too_large` 413, `invalid` 422, `rate_limited` 429.
- Rate limit: each session may burst 40 requests, then 10 a second; beyond that, 429.
- Versioning: the path carries the version (`v1`); a breaking change gets `v2` beside it.
- Idempotency: `GET` changes nothing; `PUT preferences` replaces the whole set; ending a session
  twice answers 404 the second time.

## Endpoints

| Method and path | Answer |
|---|---|
| `GET session` | `user_id`, `roles`, `device_id`, `device_enrolled`, `purpose`, `csrf`, `sections` (the screens this person has), `api_version` |
| `GET status` | `gateway` (`reachable`), `state`, `emergency_stop`, `tools` (from `get_system_status`) |
| `GET capabilities` | `tools`: name, description, catalog group, `read` or `write`, `destructive`; `groups` in catalog order |
| `GET models` | `models` (from `list_models`) and `backends` (from `list_inference_backends`), each empty when the person may not use the tool |
| `GET preferences` | `theme` (`system`, `light`, `dark`), `text_preference` (`quality`, `speed`), `reduce_motion` |
| `PUT preferences` | the same object, all three fields (unknown fields are refused); audited as `workspace_preferences` |
| `GET sessions` | the person's own workspace sessions: `handle` (not the cookie), `label` (for example "Safari on macOS"), `address` (`loopback` or `tailnet`), `current`, `started_seconds_ago`, `seen_seconds_ago`; and `device_id` |
| `DELETE sessions/{handle}` | ends one of the person's own sessions (someone else's handle answers 404); audited |
| `POST sessions/end-others` | ends every other session of the person; answers `ended` (a count); audited |

## The page

`/workspace/` (the page, CSP `'self'` only, no camera or microphone), `/workspace/sw.js` (the
service worker, scope `/workspace/`), `/workspace/manifest.webmanifest`, `/workspace/icon-*.png`,
`/workspace/assets/*`. The service worker caches the page shell and static files only: never an
API answer or a sign-in step.
