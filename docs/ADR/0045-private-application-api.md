# ADR-0045: Private application API

Status: Decisions accepted by the owner on 2026-12-27. AP1–AP4 built and tested (2026-12-27).

## Context

`docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 13 asks for scoped application endpoints for
future desktop, mobile, automation and enterprise integrations: conversations, messages,
projects, capabilities, models, inference backends, private artifacts, knowledge graphs,
computer automation sessions, voice sessions, video generation jobs, job status and
cancellation, events, approvals, devices and notifications. It also asks for documented
authentication, authorization, schemas, versioning, rate limits, idempotency and error handling,
and says external clients must receive only their explicitly authorized scopes. Section 1 says
the application API, the workspace and MCP share one secure execution architecture.

Today there are three interfaces: MCP (bearer tokens from device clients), the workspace
(browser sessions, W1–W6) and the managed viewer. None is a general API for applications.

## Owner decisions (2026-12-27)

1. **Sign-in: a person signs in through each app.** Each application is a Keycloak client the
   owner registers with `pelctl`. A person signs in through the app (OAuth 2.1 authorization code
   with PKCE); the app holds 5-minute, audience-bound access tokens. No long-lived keys and no
   headless service apps in this phase.
2. **Reach: the Spark first.** Built and tested on 127.0.0.1. Forwarding `/api` on the tailnet is
   a separate owner decision after it passes.
3. **File contents: details only.** The API lists private files and their details, never their
   contents, exactly as MCP does; contents open only in the managed viewer, which an app may link
   to.
4. **Scopes: per catalog tool group, read and write.** About 20 groups from `pel_core.catalog`
   (Jobs, Private files, Knowledge graph, Video generation, ...), each as `<group>:read` and
   `<group>:write`. The gateway still decides every tool.

## Design

### One authorization path

The API is a third front door on `GatewayService`, like the workspace relay: every tool it
reaches goes through `GatewayService.call` (Cedar, effect permits, release guard, ledger,
receipts, audit, output schemas), and conversations go through the workspace's
`ConversationManager`, which itself calls the gateway. No second execution or security platform.

### Identity and the scope ceiling

- **Registry.** `pel.clients.kind` gains `application`. A new table `pel.application_scopes
  (client_id, scope)` holds each app's ceiling. Only `pel_migrator` writes either (the gateway
  role reads). An application client is a public Keycloak client (PKCE, no secret) with
  registered redirect addresses (loopback for desktop apps, a custom scheme for phone apps), its
  own `device_id`, and the recipient profile `external_safe`.
- **Owner commands.** `pelctl add-app <id> --redirect ... --scope ...`, `pelctl list-apps`,
  `pelctl set-app-scopes`, `pelctl remove-app` (revokes at once). The console may revoke an app,
  like a device, but never register one (owner decision on issuance, R31).
- **Tokens.** A new Keycloak client scope `pel-api` adds the API's resource address to `aud`; the
  API accepts only tokens carrying it, and MCP does not accept them (and the API does not accept
  MCP tokens): an MCP token cannot be replayed on the API or the reverse.
- **Context.** `RegistryIdentityResolver` puts the app's ceiling into `TrustedContext` as
  `client_scopes` (from the registry, never from token claims; `None` for every other client).
- **Enforcement in the gateway.** `GatewayService._permitted` (discovery) and `_dispatch` (every
  call) refuse a tool whose group's scope (`read` for tools without side effects, `write`
  otherwise) is not in `client_scopes`. A refusal looks like any policy denial. So an app sees
  and runs only what both the person and the app may: the ceiling intersects, never adds.
  Revocation of the app, the device, the person, a role or a grant applies on the next request.

### Endpoints (`/api/v1`, JSON only)

| Family | Endpoints | Through |
|---|---|---|
| Capabilities | `GET capabilities` | `visible_capabilities` (already scope-filtered) |
| Tools | `POST tools/{name}` | `GatewayService.call`, any tool the person and the app may use |
| Conversations, messages, projects | `GET/POST conversations`, `GET/PATCH/DELETE conversations/{id}`, `POST conversations/{id}/messages`, `GET answers/{id}`, `POST answers/{id}/cancel`, `GET/POST/PATCH/DELETE projects` | `ConversationManager` (the same rows as the workspace: a conversation started in an app continues in the workspace) |
| Models, backends | `GET models`, `GET inference-backends` | `list_models`, `list_inference_backends` |
| Private files | `GET artifacts`, `POST artifacts`, `DELETE artifacts/{id}` | artifact tools; details only, a viewer link for contents |
| Knowledge graphs | `GET documents`, `POST graphs` (build from a document), `POST graphs/query`, `POST graphs/answer` | graph tools (the query and answer tools take an entity or a question, not a document) |
| Video jobs | `GET video-workflows`, `POST video-jobs` | video tools |
| Jobs | `GET jobs`, `GET jobs/{id}`, `GET jobs/{id}/result`, `POST jobs/{id}/cancel` | job tools (`get_job_result` re-checks the live grant) |
| Events | `GET events?after=<cursor>` | new: content-free changes of the person's own jobs, approvals and access requests (kind, id, state, time); polling with a cursor, no streaming (whole-response JSON, as for MCP) |
| Approvals, access | `GET approvals`, `GET access-requests`, `POST access-requests` | `list_my_approvals`, `get_access_status`, `request_access`; approvals are shown, never decided (owner) |
| Devices | `GET devices` | new: the person's own app authorizations and workspace sessions, read-only |
| Notifications | `GET notifications` | the content-free "finished" events (the fixed `FINISHED_NOTICE` text) |
| Computer automation, voice | not routed | blocked: NOCA (W4) and speech (A1); added when those exist |

### Cross-cutting rules

- **Versioning.** The path carries the major version; within `v1` changes are additive only;
  every response is `Cache-Control: no-store`.
- **Errors.** `{"error": "<code>"}` with the same mapping as the workspace relay (403 policy,
  422 invalid, 409 queued or limits, 410 expired result, 404 unknown or not yours, 413 too large,
  429 rate, 503 unavailable). Never detail that echoes input.
- **Rate limits.** A budget per person and app (as the workspace's per session), plus the
  existing job, conversation, artifact and pool limits.
- **Idempotency.** An `Idempotency-Key` header becomes the job's `idempotency_key` or the
  message's `client_key`, so a retried request returns the first result.
- **Ingress.** Bodies read only through `read_limited`, JSON through `load_json`, NUL refused,
  `FailClosed` inside the app (W6 rules). Bearer only: no cookies, so no CSRF; no CORS (browser
  pages are the workspace's job).
- **Documentation.** An OpenAPI 3.1 document and `docs/APPLICATION_API.md`, generated from the
  routes and the tool schemas and checked by `make docs`.

## Plan

| Step | Builds | Tests |
|---|---|---|
| AP1 identity and ceiling | migration (kind `application`, `application_scopes`), `pelctl` app commands, Keycloak `pel-api` scope and a synthetic test app, `client_scopes` in the context, enforcement at discovery and call | unit: ceiling at discovery and call, intersect not add; services: an app sees only its scopes, audience separation both ways, revocation of the app applies at once |
| AP2 the API, tools side | the `/api/v1` app (bearer, budget, bounds, FailClosed); capabilities, tools, models, backends, artifacts, jobs, graphs, video, approvals, access | services: parity with MCP and the workspace tool by tool; the W6 malicious and oversized battery; idempotency |
| AP3 conversations and events | conversations, messages, projects; events, devices, notifications | services: continuity with the workspace, content-free events, people isolated |
| AP4 documentation | OpenAPI and `docs/APPLICATION_API.md`, checked by `make docs`; a synthetic sample client (PKCE against Keycloak, loopback) | the sample client runs end to end on the Spark |

Later, each an owner decision: `/api` on the tailnet; headless automation apps.

## Consequences

- One more front door to test in every release (R1), on the same call path as the others.
- Apps that need private file contents send people to the managed viewer.
- Keycloak gains one client scope and one public client per registered app; registering an app is
  an owner action, like issuing a grant.

## As built: AP1 (2026-12-27)

- Migration 0035: `pel.clients.kind` allows `application`; `pel.application_scopes (client_id,
  scope)` with the same pattern check as `pel_core.scopes.SCOPE_PATTERN`; read by the gateway
  and console roles, written only by `pel_migrator`.
- `pel_core.catalog.SCOPE_GROUPS` gives each of the 22 tool groups a stable scope name;
  `tool_scopes()` maps every tool to it (a unit test fails if a group has none, or a tool is in
  two groups). `pel_core.scopes.within_client_scopes` is the one check, used by
  `GatewayService._permitted` (discovery), `permits` (stored results, notifications) and
  `_dispatch` (every call; refusal `POLICY_DENIED` with reason `outside_client_scope`).
- `RegistryIdentityResolver` puts the app's scopes into `TrustedContext.client_scopes` (also for a
  job owner, so a job keeps its app's ceiling); it refuses an application client without a
  `pel-api` token and a `pel-api` token from any other client.
- Owner commands: `pelctl add-app pel-app-<name> --tenant <t> --scope <group>:read ...`,
  `pelctl set-app-scopes`, `pelctl list-apps`, `pelctl revoke-app` (final). The sign-in client:
  `uv run python tools/keycloak_setup.py app pel-app-<name> --redirect <loopback or app scheme>`
  (public, PKCE S256, scope `pel-api` only, no wildcards).
- Keycloak: client scope `pel-api` adds `Settings.api_resource_url` (`<public URL>/api`) to
  `aud`; `pel-app-test` (password grant, synthetic) for tests, seeded with read scopes only.
- Tests: `tests/unit/test_ap1_scopes.py` (5), `tests/services/test_ap1_applications.py` (4).

## As built: AP2 (2026-12-27)

- `pel_core.api.app.ApplicationApi`, mounted at `/api` when `PEL_ENABLE_APP_API` is on (off by
  default), hosts `127.0.0.1` and `localhost` only. Sign-in: `Authorization: Bearer` with a
  `pel-api` token (a token in the query string is refused), verified for the API audience and
  resolved by the registry (AP1); anything else is 401 with `WWW-Authenticate: Bearer`.
- `GET v1/capabilities` (the visible tools with their schemas, group and read/write kind),
  `POST v1/tools/{name}`, and the resource routes in `ROUTES`: models, inference backends,
  artifacts (details only), documents, jobs (list, status, result, cancel), graphs (build, query,
  answer), video workflows and jobs, approvals (shown only), access requests. Each is one
  `GatewayService.call`; payloads are the tools' own released outputs.
- Errors: `{"error": "<code>"}`; 401 sign-in, 403 policy (and outside the app's scopes, which
  looks the same), 422 invalid, 409 queued or limits, 410 expired result, 413 too large, 429
  rate, 503 unavailable; a `review_id` when an approval is waited for.
- `Idempotency-Key` is passed as the tool's own `idempotency_key` where the tool declares one
  (for example `submit_mock_task`, `generate_text`, `ask`); elsewhere it is refused
  (`idempotency_not_supported`), so an app knows. Identical unfinished jobs are reused anyway.
- Ingress as in W6: bounded bodies, deep JSON invalid, NUL refused, a budget per token, routes
  without a body accept at most `{}`, unknown query parameters refused, `FailClosed` inside.
  No CORS headers.
- Tests: `tests/unit/test_ap2_routes.py` (1), `tests/services/test_ap2_api.py` (9): off by
  default, sign-in, capabilities equal MCP narrowed by scopes, every route ends as its tool does
  over MCP for three people, files details only, jobs and idempotency, abuse, revocation and
  scope changes at once, access requests.

## As built: AP3 (2026-12-27)

- Conversations, messages, answers, retries and projects at `/api/v1/conversations...`,
  `answers/...`, `messages/{id}/retry` and `projects...` run the workspace's own `ChatApi`
  handlers on the same tables (a conversation started in an app continues in the workspace and the
  reverse), behind a new API-only scope `conversations:read|write` (`pel_core.scopes.
  API_SCOPE_GROUPS`). Sending a message still needs the scope of the tool it runs (`planner` or
  `local_inference`), and reading its answer `jobs:read`. `AppChat` keeps the person's saved notes
  out of every application's context (`memory_allowed` is always false); notes have no API route.
- `GET events?after=<cursor>`: changes of the person's own jobs, approvals and access requests
  (kind, id, state, time and, for jobs, the tool name; never inputs or results), from
  `list_my_jobs`, `list_my_approvals` and `get_access_status` through the gateway, so an app sees
  only events of lists its scopes let it read. The cursor carries the newest time returned and the
  events already returned at that time, because the lists give times to the second.
- `GET notifications?after=<cursor>`: finished jobs, each with the fixed `FINISHED_NOTICE` text.
- `GET devices` (needs `self_service:read`): this application (client, device, scopes) and the
  person's workspace browser sessions (labels and ages, never a cookie value).
- Tests: `tests/unit/test_ap3_events.py` (2), `tests/services/test_ap3_api.py` (5).

## As built: AP4 (2026-12-27)

- `pel_core.api.routes` is the one route table; the server and the documentation both read it.
  `pel_core.api.openapi` builds an OpenAPI 3.1 document from it, the tools' own closed schemas and
  the conversation request models. `tools/api_reference.py` writes
  `docs/openapi/application-api-v1.json` and the generated tables of `docs/APPLICATION_API.md`;
  `make docs` fails when either is out of date.
- `Idempotency-Key` on a message is its `client_key` (as decided above, but missing until now), and a
  conversation, event or device route now refuses a key or query parameter it does not take instead
  of ignoring it.
- `examples/application_client`: a standard-library client and a guided tour. Tokens stay in memory;
  no redirect, no proxy, https or loopback only; `state`, `nonce` and PKCE S256; one renewal, then
  sign in again.
- Tests: `tests/unit/test_ap4_openapi.py`, `tests/unit/test_ap4_client.py`,
  `tests/services/test_ap4_contract.py` (all 36 documented operations answered by the running API and
  validated against the published schemas) and `console/tests/sample-client.spec.ts` (the tour with a
  real Keycloak sign-in in Chromium and a real revocation). No OpenAPI validator is installed, so the
  document is checked against JSON Schema 2020-12 and the served routes, not the OpenAPI metaschema.
