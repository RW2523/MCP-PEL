# Changelog

No release has been published. Everything below is local work on the reference DGX Spark,
synthetic data only. Labels follow the project rule: device-verified means a test ran on the GB10.

## Unreleased, branch `stage2-f1`: answers appear as they are written (2027-01-01)

- A written answer in the workspace's chat appears while the model writes it (ADR-0063). Switch: `PEL_STREAM_TEXT_ANSWERS`. Your permission
  is checked at every reading. Answers from private data still appear only after their release checks.
- The first answer after a start no longer takes 40 s: the gateway asks the model one fixed practice question itself. The page follows an
  answer as it grows, unless you scrolled up.
- NVIDIA VoiceChat 11B was built and tested apart from the product (ADR-0062). It answers fast but missed three pass marks, so it is not
  connected to anything.

## Unreleased, branch `stage2-f1`: the model stays loaded, pictures in the chat (2027-01-01)

- The chat's model is loaded when the gateway starts and stays loaded, so an answer no longer waits for it (ADR-0061). Switch:
  `PEL_KEEP_TEXT_MODEL_LOADED`. It makes room when a job needs the memory and waits while the Spark is hot.
- A picture, video or sound you made shows inside the chat answer and in Studio, in the same window. Only your own files.
- Answers show sooner: a new job wakes the workers, and the page asks more often while an answer is young.

## Unreleased, branch `stage2-f1`: every tool from the chat, and a new look (2027-01-01)

- Workspace chat: type what you need and the local model suggests one of your tools with its inputs. Reading runs at once; what
  changes something waits for your click; approvals still go to the owner (ADR-0060). Still 81 tools, migration 0041.
- A Tools menu with a form for every permitted tool, file attachments, and an Execution panel with steps, sources and receipt.
- New look for the workspace, the console and the viewer: dark side bar, question box on Home, Studio, tabs, phone and tablet.
- `analyze_document` also reads plain text files (0.3.0).
- A question list for the chat (`bench/chat_questions.toml`), asked to the real model with `tools/chat_questions.py`.

## 0.4.0rc1 (release candidate, not tagged): final acceptance (2026-12-31)

- One list of everything still open: `docs/FINAL_ACCEPTANCE_CHECKLIST.md`. Notes: `docs/RELEASE_NOTES_0.4.0rc1.md`.
- The package version now says what it is (it was still 0.0.1).
- PEL-Bench can wait for the Spark to cool before each question (`--cool-below`).
- A hardware test for search quality, summaries and comparisons is written. It has **not run** (GPU work is paused).

## Unreleased, branch `stage2-f1`: the six planned parts that were missing (2026-12-31)

- Collections: your own named groups of documents. They share nothing and give nobody access (ADR-0054).
- Search by words, by meaning, by the knowledge graph or all together; the answer says which was used and why (ADR-0055).
- `summarize_documents` and `compare_documents`: every point cites its passages; one that they do not support is dropped (ADR-0056).
- `delete_knowledge_graph`; the coder's test runs with their output, private-looking parts removed (ADR-0057).
- Auto can also plan graphs, summaries, video, sound, agents and workflows. **Off by default** (`PEL_PLANNER_EXTENDED`) until it
  has been measured with the real model (ADR-0058).
- Workspace: Collections, Summarise or compare, Structured output (form, table, JSON), test runs, started work in a chat.
- Tools: 81 (was 74). Migration 0040. No new package. Nothing ran on the GPU.

## Unreleased, branch `stage2-f1`: fixes from a full code review (2026-12-31)

- About 20 defects fixed, each first reproduced by a test that fails on the earlier code. List, parts and tests:
  `docs/REMEDIATION_2026-12-31.md`. Nothing ran on the GPU.
- Security: a repeated call no longer returns a stored result to someone whose permission ended; a number in a question is
  taken as a pay threshold only when it cannot be anything else; a picture keeps the label its owner chose; an open page
  signs out after 15 idle minutes; "signed out" appears only when the Spark confirmed it; the emergency stop waits for
  nothing and misses nothing; private work folders left by a crash are removed.
- Jobs: cancelling during a heat pause, live sessions that end while their model loads, approved actions whose job died,
  and applications after a failed database write now recover.
- `propose_meeting_times` has a new required field, `calendar_complete`.
- Screens: workflow previews, lists that follow changes, older messages, and PDF, Word and Excel text in the viewer.

## Unreleased, branch `stage2-f1`: recorded video, private applications, Auto (2026-12-31)

- `analyze_video` looks at pictures from a stored MP4 with the local model and says what is seen when; `process_video` cuts
  a part, takes one picture or the sound (ADR-0051). `store_artifact` takes MP4, up to 16 MiB in the workspace.
- `list_private_apis` and `invoke_private_api` call one reviewed action of an application on this Spark
  (`PEL_ENABLE_PRIVATE_APIS`, off by default; ADR-0052). Every change waits for an approval of that exact call.
- Voice: your words can appear while you talk, and a finished job is said aloud.
- Fixed: Auto now sends general questions to the text model instead of refusing them or listing its tools.
- Tools: 74 (was 70). Pool `video`. No new package.
- Making a video now pauses whenever the board is hot and then goes on (`PEL_HEAT_PAUSE_C`, 70 °C; ADR-0053). Both video
  tools finish clips of up to 5 seconds at 77 °C at most; before, one second already reached 84 °C. Videos take longer.

## Unreleased, branch `stage2-f1`: speech and voice (2026-12-30, ADR-0050)

- `transcribe_audio`, `generate_audio` and voice sessions in the workspace (`PEL_ENABLE_SPEECH`, off by default).
  Local models on the processor, no GPU. A spoken request is sent as an ordinary message.
- `store_artifact` takes WAV recordings, rebuilt without anything but the sound. The viewer plays them.
- Fixed: `list_models` failed when video generation was on.
- Speech runs on the efficient cores only: 55 °C at most instead of 83 °C, and somewhat slower.
- Spoken answers start sooner: the page asks for them in parts, so the first words come after about 3.5 s instead of after
  the whole answer is made. Talking while a part is being made no longer loses what was said.
- Fixed: a question repeated within an hour showed an empty answer in the workspace. The reused answer now comes with the
  reply, through the same checked result call.
- The heat guard also covers speech. Migration 0039. Tools: 70 (was 66).
- New dependency group `speech` (sherpa-onnx 2.0.4). Its wheel contains GPL-3.0 code: see the ADR before
  redistributing a build.

## Unreleased, branch `stage2-f1`: a loading model no longer looks stuck (2026-12-30)

- A job's status says `waiting_for: "model_start"` while its local model loads (`get_job_status` 0.2.0 and every
  tool that starts a job, the application API, the workspace).
- `estimate_job_resources` no longer counts automated tests in its typical times.

`v0.3.0` was tagged on 2026-12-30 on `85fdb02` (owner). It is a tag, not a published release.

## In v0.3.0: JPEG scans and scanned PDFs (2026-12-29, ADR-0049)

- `store_artifact` takes JPEG. The file is rebuilt without its place, device and other metadata (migration 0038).
- `analyze_document` 0.2.0 reads JPEG scans and up to 10 PDF pages without text, and reports
  `model_read_pages` and `unread_pages`. Run with the real model on the DGX Spark.
- Fixed: the vision model was made to answer in JSON and returned nonsense for some clean pages, which counted
  as read. It now answers in plain text, and an answer without letters or digits counts as unread.
- First runs with the real model: structured output, and graphs since relations need evidence.
- Fixed: a workspace page that lost the network while loading did not recover when it returned.
- Fixed: a scan, or a workflow's model step, could load the GPU while the heat guard was holding other work.

## In v0.3.0: NOCA step N1, simulated (2026-12-29, ADR-0048)

- Browser tasks on reviewed targets (`PEL_ENABLE_AUTOMATION`, off by default): actions judged by their
  effect, one approval to start and one for every submission, screenshots only in the managed viewer.
- The only target is **simulated**. NOCA is not installed and no real computer is controlled.
- Tools: 66 (was 62). Migration 0037 adds the `automation` worker pool.
- Fixed: a database test left a saved note behind on every run until the test person's limit was reached.

## In v0.3.0: dependency scan repeated (2026-12-29)

- All 164 locked packages (58 Python, 106 npm) checked against OSV: no known advisory.
- Fixed: the scan tool now stops with an error if OSV's answer is incomplete.

## In v0.3.0: one client for local applications (2026-12-27)

- Fixed: a confined model step failed on machines whose Python keeps web certificates in `/etc/ssl`.
- Fixed: a proxy setting in the environment no longer applies to calls to MCP-PEL's own applications.

## In v0.3.0: graph evidence, contradictions, export; structured output (2026-12-27, ADR-0046, ADR-0047)

- A graph relation is kept only with a sentence that states it, and that sentence is shown (migration
  0036). Denials are kept apart; possible contradictions between documents are listed and mark an
  answer `disputed`; every reached limit is reported. Graphs built earlier are `outdated`: rebuild them.
- `export_knowledge_graph`: the owner's private JSON copy of one graph (managed viewer only).
- `generate_structured_output`: text into one JSON object in the caller's own (bounded) JSON Schema,
  validated by code; an answer that does not fit is withheld.
- Tools: 62 (was 60). Not run on the GPU: the new extraction prompt and structured output.

## In v0.3.0: AP4 API reference and sample application (2026-12-27, ADR-0045)

- `docs/APPLICATION_API.md` and an OpenAPI 3.1 document, generated from the routes and schemas the
  server uses and checked by `make docs`; a sample application (`examples/application_client`) with a
  real PKCE sign-in, run end to end in a browser test.
- `Idempotency-Key` now names a message; routes refuse a key or query parameter they do not take.

## In v0.3.0: AP3 conversations, events and devices (2026-12-27, ADR-0045)

- Applications reach the person's own conversations, messages and projects (the same rows as the
  workspace) with the new `conversations:read|write` scopes; the person's saved notes never join
  an application's context. A content-free event feed and notifications follow a cursor that
  never skips a change within the same second; `devices` shows the application and the person's
  workspace sessions.

## In v0.3.0: AP2 application API endpoints (2026-12-27, ADR-0045)

- `/api/v1` on the gateway (`PEL_ENABLE_APP_API`, off by default, loopback only): capabilities,
  any permitted tool, and resource routes for models, inference backends, private files (details
  only), documents, jobs, knowledge graphs, video, approvals and access requests. Each request is
  a `pel-api` bearer token resolved by the registry and one `GatewayService.call`, so the same
  policies, release checks, receipts and audit as MCP apply, narrowed by the app's scopes.
  `Idempotency-Key` where a tool declares one, refused elsewhere; W6 ingress rules throughout.

## In v0.3.0: AP1 application identity and scopes (2026-12-27, ADR-0045)

- Applications are a new kind of client the owner registers with `pelctl add-app`, each with the
  tool-group scopes it may use (`<group>:read|write`, migration 0035). A person signs in through
  the app (Keycloak, PKCE; `tools/keycloak_setup.py app ...`); its tokens carry the new `pel-api`
  audience, which MCP refuses, and the gateway lets it see and run only what both the person and
  the app's scopes allow, at discovery and at every call. Changes and revocation apply on the
  next request. The API endpoints themselves come in AP2.

## In v0.3.0: W6 workspace validation (2026-12-27)

- Validated the workspace across people, browsers (devices), expired sessions, revoked
  permissions, dropped connections, concurrent jobs, resource limits and invalid or malicious
  requests, and against MCP tool by tool (`docs/W6_WORKSPACE_VALIDATION.md`).
- Fixed what it found: request bodies in the workspace and console are bounded before they are
  read (`pel_core.web.body`); deeply nested JSON is invalid (422), not a server error; NUL
  characters are refused as `INVALID_SCHEMA` at the gateway for every channel and as invalid in
  workspace text, ids and searches; client text compares safely when it is not ASCII; the mounted
  workspace and viewer fail closed themselves (fixed 503, not a bare 500); the page closes at once
  when the session has ended; a resent chat message keeps its key, so a lost reply never starts a
  second job; the Automation section fits a tablet.

## In v0.3.0: W5 mobile and live interaction (2026-12-27, ADR-0044)

- The workspace's Live screen starts, changes and stops the person's own live vision sessions
  through the relay; a red indicator with the time left shows on every screen while one runs.
  `get_vision_observations` 0.2.0 reports `seconds_left`, counted from when the model is ready.
  The camera still opens only in the managed viewer, which shows the same indicator and turns
  the camera off when its page is hidden. Nothing asks for the microphone.
- On a phone the bottom bar holds four sections plus More; Home shows the person's running
  jobs; the job list is fetched once, every 15 seconds while visible. Optional notifications on
  an open page say only "A job finished" (preference `notify_finished`, migration 0034; no web
  push). Settings offers "Install as an app". The viewer fits a phone; text and code wrap or
  scroll inside their view. Approvals stay off the phone (owner decision).

## In v0.3.0: D1 MCP server bridge (2026-12-26, ADR-0043)

- Reviewed downstream MCP servers (`bridge/servers/<id>.toml`, `PEL_ENABLE_BRIDGE`, off by
  default): allowlisted tools under MCP-PEL's own names, descriptions and closed schemas, each
  definition pinned by digest. Every call runs the server in a confined step with no network and
  goes through Cedar, the output check and the audit; a changed definition or a breaking result
  is refused and recorded as an incident (migration 0033). Tested with a synthetic server only.

## In v0.3.0: D1 OpenAPI importer (2026-12-26, ADR-0042)

- `tools/import_openapi.py` turns a local application's OpenAPI 3 document (a file, JSON or
  YAML) into a draft adapter with `operations.toml`: closed, bounded schemas, side effects,
  and every operation disabled. Only `http://127.0.0.1:<port>` applications; nothing fetched.

## In v0.3.0: D1 execution cache (2026-12-26, ADR-0041)

- An identical request by the same person, under the same grant, roles, purpose, policy,
  models and tenant data, within a reviewed window (an hour for seven read-only tools), gets a
  finished job with the earlier result instead of running again. Migration 0032 (`cache_key`,
  `reused_from`). `PEL_EXECUTION_CACHE` turns it off.

## In v0.3.0: D1 disclosure preview (2026-12-26)

- `preview_execution` 0.2.0 also says what could leave: the result's fields, its label, its
  destinations (caller, managed viewer, outside the Spark) and whether the release ledger
  records it. Declarations only: the data is never read and nothing is spent.

## In v0.3.0: D1 adapter SDK (2026-12-26, ADR-0040)

- `pel_core.sdk`: the adapter contract, helpers (grant, strict parameters, cancellation,
  loopback-only HTTP, bounded JSON) and certification in one public package.
- Manifests declare data handling (`[data]`: at most L2, release formats, results inherit
  their inputs' label), and settings and secrets by name only. All six manifests updated.
- `tools/new_adapter.py` writes a draft adapter (manifest, skeleton, test) to
  `adapters/drafts/`, which the gateway never reads; `make certify` names every gap, and
  `make docs` certifies every reviewed manifest. Developer guide: `docs/ADAPTER_SDK.md`.

## In v0.3.0: heat guard (2026-12-26)

- GPU pools (`uses_gpu` in the pool file: llm, embeddings, vision, agent) wait while the Spark is
  hot (80 °C, until below 75 °C) and stop a running job at 90 °C as `overheated`. Hottest of the
  GPU and every thermal zone, read only; settings `PEL_HEAT_*`. Mock-tested and tested against
  PostgreSQL with fake readings; the real sensors are read on the Spark, but no GPU load has
  been run with it yet (waiting for the owner's cooling check).

## In v0.3.0: W4 automation in the workspace (2026-12-24, ADR-0039)

- `list_my_jobs` and `list_my_approvals`: a person's own job history and approval requests,
  never a request, result, input or message text.
- The workspace's Automation screen: agents and the coder (a proposed change opens in the
  managed viewer; applying it still needs the owner's approval and makes only a local branch),
  reviewed workflows with previews and daily schedules, schedules, job history with results and
  stop, approvals and access requests, and updates while the page is open.
- When an action needs approval, the workspace relay returns the person's own approval id.
- NOCA is not built: it needs the owner's decisions (install, target machine, local model).

## In v0.3.0: W3 video generation (2026-12-24, ADR-0038)

- Wan 2.2 TI2V 5B on MCP-PEL's own ComfyUI (owner approved the 18 GB download; Apache-2.0;
  every file pinned by SHA-256): `generate_video`, `generate_video_from_image` (from the
  caller's own PNG at L2 or below) and `list_video_workflows`, from two reviewed templates;
  480p or 720p, 16:9, 9:16 or 1:1, 1–5 seconds, 16 or 24 fps.
- Videos are checked as MP4 and stored as private artifacts (migration 0031); the managed
  viewer plays them with byte ranges and exports them only on an explicit download.
- The workspace's Knowledge screen gains a Video card.
- Fix: `list_artifacts`'s output schema did not allow `video/mp4`, so the gateway's output check
  would have refused a person's whole list once they had a video (found by the services test).

## In v0.3.0: W3 knowledge graph and Knowledge screen (2026-12-24, ADR-0037)

- Knowledge graphs in PostgreSQL (migration 0030, owner decision): `build_knowledge_graph`
  (Qwen4 proposes triples per chunk; only facts whose names occur in the chunk are kept, with
  their document and chunk), `query_knowledge_graph` (an entity and its relations, depth 1–2)
  and `answer_from_graph` (GraphRAG: graph facts plus Qdrant excerpts, withheld unless every
  citation and number traces). A graph follows its document's access, label and deletion.
- The workspace's Knowledge screen: upload, label, make searchable, analyse, delete files;
  documents and their graphs; cited answers from documents or graphs; a graph view drawn in
  plain SVG; image creation. Raw content opens in the managed viewer.
- One allowlisted tool relay (`POST tools/{name}`) on the gateway's call path.
- Fix: `list_documents` lists newest first (sorted by id it cut new documents off after 200).
- Fix: a document too large to chunk now fails with `document_too_large` instead of an
  unhandled error.

## In v0.3.0: W2 conversations (2026-12-24, ADR-0036)

- Conversations in the workspace: new, history, search, rename, delete, projects, on any of the
  person's devices. Each message is one gateway call: auto (`ask`, the planner picks the tools) or
  text (`generate_text` with the conversation as bounded context; quality or speed).
- Answers are never stored by the workspace: each is the released `get_job_result`, fetched
  again each time, so a revoked grant withdraws it.
- Progress, stop, retry, preview (`preview_execution`), receipt check (`verify_receipt`); a
  Markdown, table and code renderer that never renders HTML, loads images or follows links.
- Optional saved notes as context for text messages (Cedar `workspace_memory`, off by default).
- Migration 0029; `PEL_WORKSPACE_RETENTION_DAYS` (default 180).

## In v0.3.0: W1 workspace foundation (2026-12-24, ADR-0035)

- The private AI workspace at `/workspace` on the gateway (`PEL_ENABLE_WORKSPACE`): React,
  TypeScript and Tailwind, light and dark, phone layout, installable with MCP-PEL's own service
  worker (static files only, never an API answer).
- Its own Keycloak client and server-side sessions; each person sees the tools, models and
  backends their MCP host may use, from the same gateway path; preferences (migration 0028);
  their own sessions, signed out one by one or all others; per-session request budget.
- `docs/WORKSPACE_API.md`.
- On the tailnet (owner approved): `deploy/tailnet/serve.sh` forwards `/workspace`.
- Fix: Keycloak's sign-in cookies are Secure over the tailnet (`--proxy-headers=xforwarded`);
  before, `tailscale serve`'s plain-http hop left them without Secure.

## In v0.3.0: F2 TensorRT-LLM and measured backend selection (2026-12-24, ADR-0034)

- TensorRT-LLM 1.3.0rc13 (arm64, digest-pinned) serving `nvidia/Qwen3-8B-FP8` in MCP-PEL's
  hardened container: no route out, telemetry off, every model file checked, loopback only,
  every call in a confined step. Device-verified on the GB10.
- One text operation for every engine (`llm.chat`, streamed so the first token is timed).
- `generate_text` gains `preference`: `quality` (default) keeps Qwen4; `speed` picks the
  backend with the shortest estimated time for the request from measurements on this Spark.
- Four tools: `list_inference_backends`, `compare_inference_backends` (read-only),
  `benchmark_model`, `evaluate_model` (developers; fixed synthetic suites; numbers only).
- `tools/measure_backends.py` and `deploy/inference/backend_measurements.json`: TensorRT-LLM,
  vLLM (same Qwen3-8B files) and Ollama measured with the same prompts.

## In v0.3.0: F1 foundation and essential capabilities (2026-12-24, ADR-0033)

- Twelve new tools on the one authorization path, each answering only about the caller:
  `get_my_permissions`, `get_disclosure_status`, `verify_receipt`, `list_models`,
  `get_model_status`, `get_system_status`, `validate_workflow`, `preview_execution`,
  `request_access`, `get_access_status`, `analyze_document`, `generate_embeddings`.
- Access requests: a person asks; only the owner decides with `pelctl` (migration 0024).
- Emergency stop: one flag, every job cancelled and MCP-PEL's models stopped; only the owner lifts
  it with `pelctl resume` (migration 0025).
- PDF, Word and Excel uploads, checked on upload and read only in a new confined step; PDFs
  through poppler's `pdftotext`, the only program that step may run (migration 0026). Scans are
  read by the local vision model and marked `model_read`.
- Lineage of every finished job, and a console view (migration 0027).

## In v0.3.0: final remediation (2026-12-23 to 2026-12-24, ADR-0032)

- A stored job result leaves only under the live grant it was made under and while every tool
  in it is still permitted; Telegram notifications ask Cedar when they send.
- Console incident counts and lists are scoped to the operator's tenant.
- A revocation is final in the database (migration 0023); only the migrator role may undo it.
- Documents labelled above L2 are never embedded.
- Cancelling an image job stops its ComfyUI prompt; steps get SIGTERM, a grace period, then kill.
- Deadlines and whether work may be re-run after a lost worker come from the pool file; work
  that released, stored or sent anything is never re-run.
- Steps refuse to run without their cgroup caps, die with the gateway, and a gateway taking
  control cleans up leftovers. OpenShell computations can be cancelled mid-run.
- A closing gateway ends its running jobs; worker ids name one process.
- HR record views are audited with the department; presentations show as slide text in the viewer.
- Validated on `276ae08`: offline 1452, services 383, browser 18, device 72, K3s 11, release
  check and a 30-minute soak passed. The Mac check is still to be run.

## v0.2.0 (local tag, not published): extended product and final stabilization (2026-12-21 to 2026-12-23)

After the local `v0.1.0` tag (the MVP, accepted by the owner after the Mac test). The final
revision passed the Mac check over Tailscale on 2026-12-23. Details, tests
and device evidence: `docs/STATUS.md`, `docs/EXTENDED_ACCEPTANCE_REPORT.md`.

### Extended phases (owner-approved, ADR-0020 to ADR-0028)
- E1 measured system state, alerts, operator commands and loopback `/metrics` (ADR-0020).
- E2 job pools and priorities from a reviewed file (ADR-0021).
- E3 agent sandboxes (OpenShell by default, a confined backend) and the locked-down coder
  profile (ADR-0022, ADR-0023).
- E4 live vision from the person's own managed viewer (ADR-0024).
- E5a schedules and presentation review; E5b the egress gateway, news digest, Telegram to the
  owner only and read-only calendar proposals (ADR-0025, ADR-0027).
- E6 optional K3s mode, locked down (ADR-0028); E7 measured, advisory forecasts (ADR-0026).

### Final stabilization
- Every model, document and image step runs in its own confined process: one model port only,
  Landlock, seccomp, per-step cgroup caps (ADR-0029); hard budgets and a disk admission floor.
- Severe violations are recorded with codes only, quarantine their job (no result, files
  withheld), raise a critical console alert and appear in a Security tab.
- The shared adapter contract runs on the real Ollama, vLLM and ComfyUI adapters (fixed: Ollama
  raised a raw transport error when stopped).
- The planner reaches documents, text and images; it is told which tools cannot run under
  resource pressure and may answer `unavailable_now`; the Qwen3.6 fallback is wired in.
- Prometheus and Grafana on loopback (ADR-0030); a read-only console Catalog (tools, labels,
  workflows, agents, sandbox limits, settings, benchmarks).
- Tool hints are true for all 36 tools; the test-only job tool is off in production.
- PEL-Bench v4 (all tools), v5 (resource pressure) and a vision set, run on the GB10.

## Unreleased: stabilization (2026-12-21)

Fixes from a line-by-line audit of the whole repository; each has a regression test that fails
on the old code. Tracked in [docs/MVP_REMEDIATION_PLAN.md](docs/MVP_REMEDIATION_PLAN.md).

### Security
- Writes need their own permit (`authorize_effect`), checked at discovery, at every call and at
  every job attempt (ADR-0019, R05).
- Every tool result is validated against its declared output schema before it leaves (R06).
- `PEL_STRICT_LOCAL=false` refuses to start; the OpenShell client is loopback-only (R11).
- The Qwen3.6 fallback profile hardened like the planner's (R03); its label corrected (R04).
- The ComfyUI checkpoint is verified by SHA-256 (R21); the sign-in nonce is checked (R22).
- A withdrawn Keycloak signing key stops being accepted within a minute (earlier audit D8).

### Reliability
- Cancelling a job that waits for memory ends it at once (R01); fencing tokens never repeat
  (R02); fair claiming counts starts, not heartbeats (R12).
- Failed and incompatible applications recover without a gateway restart (R17).
- A workflow fallback that is itself unavailable fails cleanly (R13); agents keep to their time
  budget within a turn (R18).
- Console and viewer work runs off the event loop the viewer shares with MCP (R23); the console's
  audit view verifies incrementally (R24) and the console exits cleanly on start-up errors (R25).

### Correctness and honesty
- `ask` output capped (R06); `get_job_result` declares workflow and document results (R20).
- MCP annotations: deletes and cancel are destructive (R07); playground agent simulations use the
  sponsor's roles (R08); `compare_privately` is L1 everywhere (R14); workflow lists type-checked
  (R15); manifests name real tools and match their profiles (R16).
- PEL-Bench never scores a failed model call as a security pass and now covers yes/no planning
  (R19). Audit reasons and times corrected (R26, R27). Direct dependencies declared (R09).
- New guides: architecture, configuration, MCP client, tool reference (generated), troubleshooting,
  backup and recovery, contributing. Console overview shows 24-hour releases and refusals (R33).

## P0–P9 (2026-12-20 to 2026-12-21)

- **P0–P1**: repository, schemas, synthetic data, CI; MCP gateway on loopback with an allowed
  aggregate and denials (A1–A11).
- **P2**: Keycloak identity, Cedar policy, release contracts, cumulative ledger, Ed25519
  receipts, hash-chained audit; Tailscale HTTPS prepared (not switched on).
- **P3**: durable jobs, execution grants, private artifacts, adapter contract and lifecycle,
  memory reservations, sandboxed executor.
- **P4**: MCP-PEL's own Ollama, `generate_text`, saved app state, the hardened Qwen4-35B-A3B-FP8
  planner on vLLM, `ask` (device-verified).
- **P5**: managed artifacts, `analyze_image`, document search with citations on Qdrant,
  `generate_image` on ComfyUI (device-verified).
- **P6**: bounded workflows, scheduling and admission, PCAD and digest-bound approvals,
  PEL-Bench baselines.
- **P7**: agent workers with OpenShell 0.1.12 sandboxes (device-verified); training and
  quantization skipped by the owner.
- **P8**: operator console (admin authority only), managed viewer, React UI, browser tests.
- **P9**: security-family test map, SBOM and licences, encrypted backup and restore drill,
  failure drills, install guide, limitations, release demonstration.
