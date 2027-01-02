# Workspace API (v1)

The private AI workspace's own API (W1, ADR-0035; conversations W2, ADR-0036), served by the gateway under
`/workspace/api/v1/` when `PEL_ENABLE_WORKSPACE` is on. It exists for the workspace page in a
person's browser; MCP hosts use MCP and applications the [application API](APPLICATION_API.md). Every tool answer it returns comes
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
- Saved notes: also the Cedar action `workspace_memory` (`policies/workspace_memory_v1.toml`).
- Writes (`PUT`, `PATCH`, `POST`, `DELETE`) need the session's CSRF token in `X-PEL-CSRF` (from
  `GET session`) and an `Origin` equal to the address the person signed in at.

## Conventions

- JSON bodies and answers; `Cache-Control: no-store` on every answer.
- Errors: `{"error": "<code>"}` with the HTTP status: `sign_in_required` 401, `forbidden` 403,
  `csrf` 403, `not_permitted` 403, `not_found` 404, `still_running` 409, `conversation_full` and
  `too_many` 409, `too_large` 413, `invalid` 422, `rate_limited` 429. A gateway refusal is passed
  on as its code in lower case (for example `policy_denied` 403, `resource_queued` 503).
- Rate limit: each session may burst 40 requests, then 10 a second; beyond that, 429.
- Versioning: the path carries the version (`v1`); a breaking change gets `v2` beside it.
- Idempotency: `GET` changes nothing; `PUT preferences` replaces the whole set; ending a session
  twice answers 404 the second time. A message sent again with the same `client_key` returns the
  same message and answer (no second job).

## Endpoints

| Method and path | Answer |
|---|---|
| `GET session` | `user_id`, `roles`, `device_id`, `device_enrolled`, `purpose`, `csrf`, `sections` (the screens this person has), `api_version`, `modes` (`assistant` if `generate_structured_output` and `generate_text` are permitted, `auto` if `ask` is, `text` if `generate_text` is), `memory_allowed` |
| `GET status` | `gateway` (`reachable`), `state`, `emergency_stop`, `tools` (from `get_system_status`) |
| `GET capabilities` | `tools`: name, description, catalog group, `read` or `write`, `destructive`, `input_schema`, `runs_directly` (no click needed in the chat), `from_chat`; `groups` in catalog order |
| `GET models` | `models` (from `list_models`) and `backends` (from `list_inference_backends`), each empty when the person may not use the tool |
| `GET preferences` | `theme` (`system`, `light`, `dark`), `text_preference` (`quality`, `speed`), `reduce_motion`, `memory_enabled` |
| `PUT preferences` | the same object (unknown fields are refused; `memory_enabled: true` is refused with 403 where memory is not permitted); audited as `workspace_preferences` |
| `GET sessions` | the person's own workspace sessions: `handle` (not the cookie), `label` (for example "Safari on macOS"), `address` (`loopback` or `tailnet`), `current`, `started_seconds_ago`, `seen_seconds_ago`; and `device_id` |
| `DELETE sessions/{handle}` | ends one of the person's own sessions (someone else's handle answers 404); audited |
| `POST sessions/end-others` | ends every other session of the person; answers `ended` (a count); audited |

## The page

`/workspace/` (the page, CSP `'self'` only, no camera or microphone), `/workspace/sw.js` (the
service worker, scope `/workspace/`), `/workspace/manifest.webmanifest`, `/workspace/icon-*.png`,
`/workspace/assets/*`. The service worker caches the page shell and static files only: never an
API answer or a sign-in step.

## Conversations (W2, ADR-0036)

Every row is the signed-in person's own: another person's id answers 404. Ids are UUIDs (job ids
are never shown). Answers are not stored by the workspace: each `result` below is the gateway's
released `get_job_result`, fetched again for that request.

| Method and path | Body | Answer |
|---|---|---|
| `GET conversations?q=&project=` | — | `conversations` (`id`, `title`, `project_id`, `updated_at`, newest first, at most 100; `q` searches titles and the person's own words), `projects`, `modes`, `memory_allowed`, `retention_days` |
| `POST conversations` | `title` (1–120, default "New conversation"), `project_id` | 201 `id`, `title`, `project_id`; audited |
| `GET conversations/{id}?before=` | — | `id`, `title`, `project_id`, `messages` (the newest 60 before `before`; a person's message has `body`, an answer its state and, once succeeded, `result`), `earlier` (how many more) |
| `PATCH conversations/{id}` | `title`, `project_id`, or `clear_project: true` | `changed`; audited |
| `DELETE conversations/{id}` | — | `deleted` (its messages go too); audited |
| `POST conversations/{id}/messages` | `body` (auto at most 2,000 characters, text at most 8,000), `mode` (`assistant`, `auto` or `text`), `preference` (`quality` or `speed`, text only; default the person's preference), `client_key` | 201 `message`, `answer` (with `state`), `context` (text: `turns_included`, `turns_left_out`, `memory_items`, `prompt_chars`) |
| `GET answers/{id}` | — | the answer: `state` (`queued`, `running`, `retry_wait`, `cancel_requested`, `succeeded`, `failed`, `canceled`, `timed_out`, or `unavailable` when the gateway no longer releases it), `attempts`, `result` or `error_code`. While a written answer is `running` it may carry `partial`, the text so far (ADR-0063) |
| `POST answers/{id}/cancel` | `{}` | the answer with its new `state` (`cancel_job`) |
| `POST answers/{id}/run` | `tool`, `arguments`, `confirmed` | 201 `message`, `answer`: runs the suggestion of an `assistant` answer once, or an earlier run again (ADR-0060). 409 `confirmation_required` unless the tool may run directly or `confirmed` is true; 403 `not_permitted`; 403 `approval_required` with `review_id` |
| `POST conversations/{id}/tools` | `tool`, `arguments`, `confirmed`, `client_key` | 201 `message`, `answer`: one tool the person picked; no model takes part. Same refusals; 422 `not_from_chat` for `store_artifact` and the voice session |
| `POST messages/{id}/retry` | `preference` | 201 a new `answer` for the same message (a person's message or its answer's id); 409 `still_running` while the last attempt runs |
| `POST preview` | `body`, `mode`, `preference` | `preview_execution`'s answer for that message: `permitted`, `runs_as_job`, `approval`, `advice`, ... (nothing runs) |
| `POST receipts/{id}/verify` | `{}` | `verify_receipt`'s answer for one of the person's receipts |
| `GET projects` | — | `projects` (`id`, `name`) |
| `POST projects` | `name` (1–80) | 201 `id`, `name`; audited |
| `PATCH projects/{id}` | `name` | `changed` |
| `DELETE projects/{id}` | — | `deleted` (its conversations stay, outside any project); audited |
| `GET memory` | — | `enabled`, `items` (`id`, `body`, `created_at`); 403 where memory is not permitted |
| `POST memory` | `body` (1–300) | 201 `id`, `body` (at most 20 notes); audited as `workspace_memory` |
| `DELETE memory/{id}` | — | `deleted`; audited |

An `assistant` answer has `step: "choice"` and, once succeeded, `proposal` (`tool`, `arguments`, `missing`, `runs_directly`): a
suggestion, nothing has run. Its run is a new answer with `step: "run"`. A tool that answers at once gives `result` with
`shown_once: true`; later its state is `not_kept`, because results are never stored.

Retention: conversations untouched for `PEL_WORKSPACE_RETENTION_DAYS` (default 180) are deleted
when the person next lists them.

## Knowledge (W3, ADR-0037)

`POST tools/{name}` with the tool's own arguments as the JSON body calls one tool through
`GatewayService.call` under the person's context: the same Cedar policies, release checks,
receipts and audit as an MCP call, and the same answer. Only these names exist here; any other
answers 404: `store_artifact`, `list_artifacts`, `delete_artifact`, `analyze_document`,
`index_document`, `list_documents`, `delete_document`, `search_documents`,
`answer_from_documents`, `build_knowledge_graph`, `query_knowledge_graph`, `answer_from_graph`,
`analyze_image`, `generate_image`, `get_job_status`, `get_job_result`, `cancel_job`,
`generate_video`, `generate_video_from_image`, `list_video_workflows` (ADR-0038).

- Every call is a write (CSRF token and Origin), whatever the tool does.
- Body at most 6.2 MB (a stored file's base64 plus its JSON).
- A refusal keeps the gateway's code: `policy_denied`, `release_denied`, `approval_required`
  403; `invalid_schema` 422; `resource_queued`, `canceled`, `timeout`, `quota_exceeded` 409;
  `result_expired` 410; others 503.
- Raw file content never comes back from a tool: documents open in the managed viewer (`/viewer`, its
  own sign-in).
- `GET previews/{artifact_id}` (ADR-0061) shows the person's own PNG, JPEG, MP4 or WAV file inside the page
  (byte ranges for MP4 and WAV). Anything else, and anyone else's file, is 404 `not_found`. Every view is audited.
- `GET session` lists `knowledge` in `sections` when the person may use `list_documents` or
  `list_artifacts`.
