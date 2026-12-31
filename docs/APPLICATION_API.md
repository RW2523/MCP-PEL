# Application API (v1)

For developers of a desktop, phone or automation application that works with MCP-PEL on behalf of
a person. MCP hosts use MCP instead ([MCP_CLIENT_GUIDE.md](MCP_CLIENT_GUIDE.md)); the browser page has its own API
([WORKSPACE_API.md](WORKSPACE_API.md)). Design and decisions: [ADR-0045](ADR/0045-private-application-api.md).

- **Reference:** [openapi/application-api-v1.json](openapi/application-api-v1.json) (OpenAPI 3.1, every request and answer schema).
- **Working example:** [`examples/application_client`](../examples/application_client/README.md).
- The endpoint, scope and error tables below and the OpenAPI document are generated from the code
  (`tools/api_reference.py`); `make docs` fails if they are out of date.

## Where it is

`http://127.0.0.1:8765/api/v1`, on the Spark only, and only when the gateway runs with
`PEL_ENABLE_APP_API=true` (off by default). It is **not** on the tailnet: that is a separate
decision for the owner, so an application on another machine cannot reach it yet.

## 1. Registering an application (the owner, on the Spark)

An application exists only after the owner registers it. Its id is `pel-app-` and a short name.

```bash
uv run pelctl add-app pel-app-notes --tenant tenant-synth-a --scope conversations:read --scope conversations:write --scope local_inference:write --scope jobs:read
```

```bash
uv run python tools/keycloak_setup.py app pel-app-notes --redirect http://127.0.0.1:8912/callback
```

The first command records the application and the scopes it may use. The second creates its
sign-in: a public client (it has no secret, because an installed application cannot keep one)
that must use PKCE. A redirect address is a loopback address or an app scheme such as
`com.example.notes:/callback`, without wildcards.

| Later | Command | Takes effect |
|---|---|---|
| change the scopes (replaces the whole set) | `uv run pelctl set-app-scopes pel-app-notes --scope jobs:read` | next request |
| see all applications | `uv run pelctl list-apps` | |
| revoke, for good | `uv run pelctl revoke-app pel-app-notes` | next request |

## 2. Signing a person in

OAuth 2.1 authorization code with PKCE (S256) at MCP-PEL's Keycloak:

1. Make a random `code_verifier`, `state` and `nonce`; listen on the redirect address.
2. Open the system browser at `<issuer>/protocol/openid-connect/auth` with
   `response_type=code`, `client_id`, `redirect_uri`, `scope=openid pel-api`, `state`, `nonce`,
   `code_challenge` and `code_challenge_method=S256`. The person signs in there; the application
   never sees the password.
3. Check that the returned `state` is yours, then exchange the code at
   `<issuer>/protocol/openid-connect/token` with the `code_verifier`.
4. Send `Authorization: Bearer <access token>` on every request.

Access tokens last five minutes. Renew with the refresh token (it changes at each use; keep the
newest). When a renewal is refused, ask the person to sign in again. Tokens in the address are
refused. An MCP or workspace token does not work here, and this API's tokens do not work there.

**What the application must do with tokens:** keep them in memory (or the platform's key store),
never in a log, a file, an address or a crash report; send them only to this API, without following
redirects; sign out at `<issuer>/protocol/openid-connect/logout`. There are no cookies and no
CORS headers: a web page cannot call this API.

## 3. What an application may do

The intersection of two lists, checked by the gateway at discovery and at every call:

- what the **person** may do (roles, grants, Cedar policies), exactly as over MCP;
- the **scopes** the owner gave the application. No scope means nothing.

Changes and revocations apply at the next request. `403 policy_denied` does not say which list
refused, or whether the tool exists.

<!-- generated:scopes -->

| Scope | Allows |
|---|---|
| `conversations:read` | the person's conversations, answers and projects |
| `conversations:write` | starting, changing and deleting them |
| `private_data:read` | `compare_privately`, `compute_privately`, `list_capabilities` |
| `jobs:read` | `get_job_result`, `get_job_status` |
| `jobs:write` | `cancel_job`, `submit_mock_task` |
| `private_files:read` | `list_artifacts` |
| `private_files:write` | `delete_artifact`, `store_artifact` |
| `local_inference:write` | `analyze_image`, `generate_embeddings`, `generate_structured_output`, `generate_text` |
| `document_analysis:write` | `analyze_document` |
| `planner:write` | `ask` |
| `inference_backends:read` | `compare_inference_backends`, `list_inference_backends` |
| `inference_backends:write` | `benchmark_model`, `evaluate_model` |
| `image_generation:write` | `generate_image` |
| `document_search:read` | `list_documents` |
| `document_search:write` | `answer_from_documents`, `delete_document`, `index_document`, `search_documents` |
| `document_collections:read` | `list_collections` |
| `document_collections:write` | `compare_documents`, `create_collection`, `delete_collection`, `summarize_documents`, `update_collection` |
| `video_generation:read` | `list_video_workflows` |
| `video_generation:write` | `generate_video_from_image`, `generate_video` |
| `knowledge_graph:read` | `query_knowledge_graph` |
| `knowledge_graph:write` | `answer_from_graph`, `build_knowledge_graph`, `delete_knowledge_graph`, `export_knowledge_graph` |
| `live_vision:read` | `get_vision_observations` |
| `live_vision:write` | `start_vision_session`, `stop_vision_session`, `update_vision_session` |
| `recorded_video:write` | `analyze_video`, `process_video` |
| `private_apis:read` | `list_private_apis` |
| `private_apis:write` | `invoke_private_api` |
| `speech:write` | `generate_audio`, `start_voice_session`, `stop_voice_session`, `transcribe_audio` |
| `coder_changes:write` | `apply_code_change` |
| `presentations:write` | `extract_presentation` |
| `self_service:read` | `get_disclosure_status`, `get_model_status`, `get_my_permissions`, `get_system_status`, `list_models`, `list_my_approvals`, `list_my_jobs`, `preview_execution`, `verify_receipt` |
| `access_requests:read` | `get_access_status` |
| `access_requests:write` | `request_access` |
| `egress:read` | `propose_meeting_times`, `read_news_feeds` |
| `egress:write` | `send_agent_notification` |
| `automation:read` | `get_computer_session`, `list_automation_targets` |
| `automation:write` | `execute_browser_task`, `stop_computer_session` |
| `workflows:read` | `list_workflows`, `validate_workflow` |
| `workflows:write` | `run_workflow` |
| `agents:read` | `list_agents` |
| `agents:write` | `run_agent` |
| `resource_estimates:read` | `estimate_job_resources` |
| `schedules:read` | `list_schedules` |
| `schedules:write` | `cancel_schedule`, `schedule_task` |

<!-- /generated:scopes -->

Two actions need more than one scope. **Sending a message** needs `conversations:write` and the
scope of the tool that answers it (`planner:write` for `auto`, `local_inference:write` for `text`),
and **reading its answer** also needs `jobs:read`. The person's saved notes are never part of an
application's conversation.

## 4. Endpoints

All paths are under `/api/v1`.

<!-- generated:endpoints -->

### Approvals and access

| Method and path | What it does | Scope |
|---|---|---|
| `GET access-requests` | Your own access requests (newest first) and what the owner decided | `access_requests:read` |
| `POST access-requests` | Ask the owner for a time-limited grant for a purpose your role allows, with a short reason | `access_requests:write` |
| `GET approvals` | Your own approval requests, newest first (at most 50): what kind, what for, and whether the owner approved or denied them, they expired or they were used | `self_service:read` |

### Conversations

| Method and path | What it does | Scope |
|---|---|---|
| `GET answers/{message_id}` | One answer: its state and, once finished, its released result | `conversations:read` |
| `POST answers/{message_id}/cancel` | Stop the job behind an answer | `conversations:write` |
| `GET conversations` | The person's conversations and projects, newest first | `conversations:read` |
| `POST conversations` | Start a conversation | `conversations:write` |
| `GET conversations/{conversation_id}` | One conversation with its newest messages; answers are fetched again under the live grant | `conversations:read` |
| `PATCH conversations/{conversation_id}` | Rename a conversation or move it to a project | `conversations:write` |
| `DELETE conversations/{conversation_id}` | Delete a conversation and its messages | `conversations:write` |
| `POST conversations/{conversation_id}/messages` | Send a message | `conversations:write` |
| `POST messages/{message_id}/retry` | A new attempt at a message whose answer finished, failed or was canceled | `conversations:write` |
| `GET projects` | The person's projects | `conversations:read` |
| `POST projects` | Create a project | `conversations:write` |
| `PATCH projects/{project_id}` | Rename a project | `conversations:write` |
| `DELETE projects/{project_id}` | Delete a project; its conversations stay | `conversations:write` |

### Private files

| Method and path | What it does | Scope |
|---|---|---|
| `GET artifacts` | List your stored artifacts: handles and metadata only | `private_files:read` |
| `POST artifacts` | Store a PNG or JPEG image, a WAV recording, UTF-8 text, or a PDF, Word, Excel or PowerPoint file privately and get an opaque handle | `private_files:write` |
| `DELETE artifacts/{artifact_id}` | Delete one of your stored artifacts | `private_files:write` |

### Discovery

| Method and path | What it does | Scope |
|---|---|---|
| `GET capabilities` | The tools this person may use through this application, with their schemas | none: the list itself is narrowed by the scopes |
| `POST tools/{name}` | Call any visible tool by name; the body is its arguments, the answer its output (see `GET capabilities` for both schemas) | the tool's own scope |

### Knowledge

| Method and path | What it does | Scope |
|---|---|---|
| `GET collections` | List your collections with the documents in them that you may see now | `document_collections:read` |
| `POST collections` | Group searchable documents you may see under a name of your own | `document_collections:write` |
| `PATCH collections/{collection_id}` | Rename one of your collections, or add and remove documents | `document_collections:write` |
| `DELETE collections/{collection_id}` | Delete one of your collections | `document_collections:write` |
| `POST comparisons` | Compare 2 to 4 documents you may see (by id or as a collection): where the passages read agree, differ or stand alone, each statement cited from its own document | `document_collections:write` |
| `GET documents` | List the searchable documents you may see: ids, labels and sharing only | `document_search:read` |
| `POST graphs` | Build the knowledge graph of one of your indexed documents: a local model reads it chunk by chunk, and only relations that a sentence of the text states are kept, with that sentence | `knowledge_graph:write` |
| `POST graphs/answer` | Answer a question from the knowledge graphs and documents you may see (GraphRAG), citing numbered facts and excerpts | `knowledge_graph:write` |
| `POST graphs/export` | Save the whole knowledge graph of one of your own documents as a private JSON file, with source sentences and possible contradictions | `knowledge_graph:write` |
| `POST graphs/query` | Look up the knowledge graphs of the documents you may see: an entity and the relations around it (depth 1 or 2), or the most-mentioned entities | `knowledge_graph:read` |
| `DELETE graphs/{document_id}` | Delete the knowledge graph of one of your own documents | `knowledge_graph:write` |
| `POST summaries` | Summarise documents you may see (up to 8, by id or as a collection), each in cited points | `document_collections:write` |

### Following

| Method and path | What it does | Scope |
|---|---|---|
| `GET devices` | This application as registered, and the person's workspace sessions | `self_service:read` |
| `GET events` | Changes of the person's own jobs, approvals and access requests; content-free | `self_service:read` for jobs and approvals, `access_requests:read` for access requests; a list outside the scopes gives no events |
| `GET notifications` | Finished jobs, each with one fixed text | `self_service:read` |

### Models

| Method and path | What it does | Scope |
|---|---|---|
| `GET inference-backends` | The local inference backends on this Spark (Ollama, vLLM, TensorRT-LLM): engine, model, precision, support label and whether each is ready, would cold-start or cannot run now | `inference_backends:read` |
| `GET models` | The local models behind the tools you may use: model, application, kind, licence and support label | `self_service:read` |

### Jobs

| Method and path | What it does | Scope |
|---|---|---|
| `GET jobs` | Your own jobs, newest first (at most 50): the tool, its state, when it was made and last changed, attempts and a failure code | `self_service:read` |
| `GET jobs/{job_id}` | The state of one of your jobs | `jobs:read` |
| `POST jobs/{job_id}/cancel` | Cancel one of your jobs | `jobs:write` |
| `GET jobs/{job_id}/result` | The result of one of your finished jobs | `jobs:read` |

### Private applications

| Method and path | What it does | Scope |
|---|---|---|
| `POST private-api-calls` | Call one listed action of a private application on this computer, with its parameters as JSON text | `private_apis:write` |
| `GET private-apis` | The private applications you may use, their actions, each action's parameters (as a JSON Schema in text) and whether it needs the owner's approval | `private_apis:read` |

### Speech

| Method and path | What it does | Scope |
|---|---|---|
| `POST speech` | Speak a text you send in English with a local stock voice | `speech:write` |
| `POST transcriptions` | Write down the speech in one of your stored WAV recordings (labels up to L2), with a local model for 25 European languages, English included | `speech:write` |

### Video

| Method and path | What it does | Scope |
|---|---|---|
| `POST video-analyses` | Look at one of your stored MP4 videos (up to 10 minutes, labels up to L2): the local vision model describes up to 8 pictures spread over it and sums them up, or answers your question | `recorded_video:write` |
| `POST video-jobs` | Make a short video from a text description with the local Wan 2.2 model and a reviewed workflow: 1-5 seconds, 480p or 720p, 16 or 24 fps | `video_generation:write` |
| `POST video-parts` | Make a new private file from one of your stored MP4 videos: cut a part of up to 2 minutes (optionally smaller or without sound), take one picture (PNG), or take the sound (WAV) | `recorded_video:write` |
| `GET video-workflows` | The reviewed video workflows and the choices each accepts | `video_generation:read` |

<!-- /generated:endpoints -->

Private files show their details only. Their contents open in the managed viewer, never here.
Approvals can be seen, not decided. Computer automation has no routes yet. Voice
sessions work only in the workspace, where the person sees that the microphone is on; an application can
have a stored recording written down or a text spoken.

## 5. Conventions

- **JSON** in and out, at most 6.2 MB (12 kB for conversations). Every answer has
  `Cache-Control: no-store` and `PEL-API-Version: 1`.
- **Versioning.** The path carries the version. Within `v1`, changes only add; accept fields you do
  not know. A breaking change would be `v2` beside it.
- **Long work is a job.** Tools that use a model return a `job_id`. Pass `wait_seconds: 0` to get it
  at once, then follow `GET jobs/{job_id}` or `GET events`, and read `GET jobs/{job_id}/result`.
  A result is released again each time under the live grant, so it can be withdrawn later.
- **Repeating a request.** Send `Idempotency-Key` (8 to 64 letters, digits, `_` or `-`) so that a
  repeat after a lost reply returns the first job or message. It works on `POST tools/{name}` where
  the tool's input has `idempotency_key`, and on sending a message. Everywhere else it is refused
  (`idempotency_not_supported`), so you never believe you are covered when you are not.
- **Events** carry kinds, ids, states and times, never content. Send the last `next` as `after`; poll
  every few seconds at most.
- **Limits.** Each token may send 40 requests at once, then 10 a second. The person's own limits
  (unfinished jobs, files, conversations) are shared by MCP, the workspace and every application.
- **Unknown query parameters** are refused, not ignored.

## 6. Errors

`{"error": "<code>"}`, sometimes with a `review_id`. Nothing you sent is repeated back.

<!-- generated:errors -->

| Status | Codes |
|---|---|
| 401 | `sign_in_required`: no token, an expired or foreign one, or access was revoked. |
| 403 | `policy_denied` (also: outside this application's scopes, not yours, or no such tool), `release_denied`, `approval_required` (with `review_id`), `not_permitted`. |
| 404 | `not_found`: no such conversation, message or project of yours. |
| 409 | `resource_queued` or `quota_exceeded` (a limit is reached: try later), `canceled`, `timeout`, `too_many`, `conversation_full`, `still_running`. |
| 410 | `result_expired`: the result is no longer kept. |
| 413 | `too_large`: refused before it was read. |
| 422 | `invalid_schema` or `invalid`: the request does not fit; `idempotency_not_supported`: this route takes no `Idempotency-Key`. |
| 429 | `rate_limited`: wait and try again. |
| 503 | `not_installed`, `backend_unhealthy`, `internal_error` or `unavailable`. |

<!-- /generated:errors -->

Handle them like this: `401`, renew the token once, then sign in again; `403`, do not retry, tell
the person they (or the application) may not do this; `409` and `429`, wait and retry; `422`, fix
the request; `503`, retry later.
