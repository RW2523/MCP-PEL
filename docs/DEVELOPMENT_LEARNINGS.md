# Development learnings

Short, actionable lessons, so research is not repeated. Each has the date and where it came from.

## MCP SDK 2.4.0 (2026-12-20, from reading the installed source and spikes)

- Use the low-level `Server` with `on_list_tools` and `on_call_tool`. `streamable_http_app(...)`
  with `host="127.0.0.1"` turns on Host and Origin checks automatically.
- Auth middleware is installed only if both `auth` and `token_verifier` are passed.
- `ctx.request.user.access_token` gives the verified `AccessToken` per request, also in stateless
  mode. Put verified claims in `AccessToken.claims`, not the raw token.
- Pass `get_tool_input_schema=lambda _: None`, or the SDK calls `tools/list` around every call.
- Never let an exception escape a handler: the SDK logs its message.
- With `resource_server_url` set, also set `validate_token_resource=True` and report the validated
  audience in `AccessToken.resource`.

## Cedar via cedarpy 4.12.2 (2026-12-20)

- `diagnostics.reasons` returns positional ids (`policy0`, `policy1`, ...), not `@id` annotations.
  Keep your own index from position to document.
- A condition on a missing context attribute is an evaluation *error*, and the policy is skipped
  silently. Always send every context attribute, and validate the policies against a Cedar schema
  at load (`validate_policies`), which catches attribute typos.
- A malformed policy gives `Decision.NoDecision`. Treat anything other than Allow or Deny, and any
  evaluation error, as deny.
- `principal in [Role::"a", Role::"b"]` and `["x"].contains(context.y)` both work in conditions.
- Parse once with `PolicySet.from_str` and reuse the handle.

## PostgreSQL and Keycloak in Compose (2026-12-20)

- Docker Compose file secrets (not swarm) are bind mounts that keep host ownership and mode. A
  mode-600 file is unreadable to the image's `postgres` user (uid 999). Running the container as
  the host user with a host data directory solves it without loosening file modes.
- Alembic's version table must have its schema before Alembic looks: create the schema in `env.py`
  before `context.configure`.
- `SELECT ... FOR SHARE` needs UPDATE privilege. To make revocation and release exclude each
  other without giving the app role UPDATE, use a per-grant advisory lock: shared for releases,
  exclusive for revocation.
- Keycloak 26 `start` mode with `--hostname=http://127.0.0.1:18080` and `--http-enabled=true` runs
  on loopback without TLS. The issuer is then that URL, so a remote client needs the same hostname.
  Plan the TLS hostname before exposing it.

## NVIDIA playbooks (2026-12-20)

- The repository has 141 directories under `nvidia/`, including `playbook-*` near-duplicates and
  DGX Station variants. Pin a commit and read the specific README when its phase starts.
- No playbook covers the P2 security stack (identity, policy, ledger, receipts). The first phases
  where playbooks drive implementation are P4 (Ollama, vLLM) and P5 (ComfyUI, VLM, RAG).

## P2 testing (2026-12-20)

- A security test that fails on the unmutated tree silently turns a mutation check into a list of
  false "caught" results. Run the plain suite first and make sure it is green before mutating.
- Fail-closed code that swallows a validation error hides real bugs (the Keycloak session-id 401s).
  Log the rejected field names, never the values.
- Intermittent failures with real identity providers are often data-shape issues (random ids).
  Sample many real tokens before assuming a format.
- Defence in depth shows up in mutation checks as "survivors" (for example PyJWT's algorithm list
  behind our own header check). Keep both layers, and add a test pinning the second one.

## Planning model (2026-12-20)

- `recipes.vllm.ai/<org>/<model>.md?hardware=dgx_spark_gb10&variant=...` returns the exact serve
  command and notes for GB10 as Markdown; much cheaper than reading the interactive page.
- Hugging Face `api/models/<id>?blobs=true` gives file sizes and parameters by dtype without
  downloading anything. "35B" Qwen4 is 56.8B stored parameters (N-gram embeddings and MTP).
- Treat model output exactly like caller input: parse into a closed model, check against the
  caller's visible capabilities, then authorize each step again. A scripted adversary backend is a
  cheap way to prove the validator, and a scripted oracle proves the scoring.

## Serving the planner on the Spark (2026-12-20, step A)

- Read a vLLM image's real version with
  `docker run --rm --network none --entrypoint python3 <image> -c "import vllm; print(vllm.__version__)"`;
  tags like `latest` on a shared machine can be months old.
- Serve with `--rm` so `docker stop` also removes the container; no separate removal is needed.
- Utilization 0.5 on GB10 held about 62 GiB of the 128 GiB unified memory for a 37.5 GB FP8
  model, leaving ample room for PostgreSQL, Keycloak and the gateway.
- vLLM's prefix cache makes repeated planning prompts (same system prompt) fast: median 0.57 s.
- Guided JSON (`response_format: json_schema`, strict) produced valid proposals in every
  thinking-off trial.

## Step B (2026-12-20)

- When a model needs `--trust-remote-code`, fetch the `.py` files at the pinned revision first, read
  them, record their SHA-256, and make the start script refuse anything else.
- Qwen4 thinking is `chat_template_kwargs.reasoning_effort` (`off`, `low`, `high`, `xhigh`), not
  only `enable_thinking`.
- A recipe's utilization figure assumes nothing else on the machine. On unified memory, add the
  host-side parts (Qwen4's N-gram table) before choosing it.
- Second loads of large checkpoints are fast from the page cache (57 GB in 29 s).

## P3.1 durable jobs (2026-12-20)

- Use the attempt counter as the fencing token: every worker write is `WHERE lease_owner = me AND
  attempts = n`. A woken-up stale worker then fails cleanly.
- Compose dynamic SQL with SQLAlchemy Core (`update(table).where(...).values(...)`) rather than
  f-strings; it keeps the "no formatted SQL" rule enforceable by a simple test.
- A database CHECK tying `state` to `lease_owner` catches state bugs the code might miss.
- Inject the clock into the store and pass times as parameters; then lease expiry, back-off and
  deadlines are testable without sleeping.
- An implicit idempotency key equal to the request digest dedupes forever; repeat requests then
  return stale results. Dedupe keyless requests only against unfinished jobs, under a lock.
- Service tests that share one database must not depend on previous runs: give each test its own
  values or keys.

## P3.6–P3.7 (2026-12-20)

- On unified memory, admit with two checks: your own reservation accounting and the live
  `MemAvailable`, which sees workloads outside the project.
- When a job cannot get resources, give the claim back without spending an attempt (fenced defer).
- Landlock with no `EXECUTE` right still lets Python import C extensions (they are mapped, not
  executed) while blocking every `execve`.
- Confine the executor *before* it reads any input; import everything it needs first.
- A probe capability that reports what the sandbox blocks makes sandbox tests concrete; keep it
  behind a flag the production runner never sets, and test that.

## P4.2 (2026-12-20)

- Never use a hex-like marker (such as `7f3a`) to prove a value is absent from stored records:
  it matches hashes and ids. Use a marker that cannot occur in hex (`QZX-PLUM`).
- A defence-in-depth control that callers can't reach (the handler ignoring a stored `model`)
  needs a test that plants the bad value directly, or a mutation check will show it untested.
- MCP hosts won't wait 90 s on one call: queue the job, wait briefly, return the job id.

## P4.3 (2026-12-20)

- A shared test database accumulates rows across runs: test "my row was (not) affected", never
  "the operation changed N rows".
- A test fixture with zero-sized resources can make a check pass vacuously (a reservation of 0 GiB
  is never created, so "released" is trivially true). Size fixtures so every check has something
  to see.
- An opt-in device test is not enough cover for a control: add a default-suite test too, or a
  mutation check will miss it.

## Audit (2026-12-21)

- A general guard placed before a specific one silently caps it: `generate_text` advertised
  16,000 characters but a 2 KB argument cap ran first. Test every advertised limit at its edge,
  not just "too big is refused".
- Revocation must reach running work: check per attempt *and* periodically during it, fail closed
  when the check itself errors, and discard results produced after authorization ended.
- Update state in memory before writing it out, so a failed write never leaves a process unable
  to leave a state.
- A Docker bridge with `enable_ip_masquerade=false` keeps published loopback ports and
  container-to-container traffic but removes the internet route; `internal: true` would also
  remove the published ports.
- Independent readers find what the author's tests do not; give them the code, not the author's
  conclusions.

## P4.4–P4.5 (2026-12-21)

- Container images may ship their own home directory with tight permissions (vLLM's `/home/vllm`
  is 770). When running as the project user, mount caches at a path you own and point every cache
  variable there.
- A test that can only reach a code path when another control already stops it can't catch that
  control's removal (the replanning cap was never hit because the retry was dropped first). Write
  the test that needs each control on its own.
- A bypass that keeps the handler's internal checks hides from tests that look only at results;
  assert on the side records the bypassed layer writes (here: the denial audit).
- Give probe prompts real instructions; a vague label ("aggregate") is a test bug, not a model bug.

## P5.1–P5.2 (2026-12-21)

- PNG metadata can be removed without an image library by rebuilding the file from an allowlist
  of display chunks; check every CRC and refuse animation chunks.
- To test text inside images without dependencies, a 5×7 bitmap font scaled ×6 is legible to
  Qwen4 vision.

## P5.3 (2026-12-21)

- Strict pydantic contracts reject a JSON list for a tuple field: use `list[...]` for request
  fields that arrive as JSON arrays.
- Measure citation precision on what the answer *cites*, not on everything retrieved; keep the
  two in separate fields.
- Layered access checks need one test per layer that disables the others' effect (inject a hit
  the store should never have returned, break the cleanup), or a mutation check cannot see them.
- Docker tmpfs mounts default to root ownership: give them the service user's uid and gid.

## P6.1–P6.2 (2026-12-21)

- `systemd-run --user --scope -p TasksMax=N -p MemoryMax=M` gives an unprivileged per-job pids
  and memory cgroup; wrap the command with `env -i` so the session variables systemd-run needs
  never reach the job.
- Run admission after de-duplication: a repeat that creates nothing must not count against a
  limit.
- A path through `[*]` in a schema must stay marked as "many" to the end, or an array can slip
  into a single-value argument.

## P6.3 (2026-12-21)

- A "lower-disclosure" form is only lower if its repeats are capped: booleans bisect a value in
  about 17 questions. Cap them per cohort in the same transaction as the ledger.
- Column-level grants must cover INSERT too, not just UPDATE, or a role can insert a row that
  already holds a decision.
- Tests that share a database must not share plan digests; give each its own input.

## P7 (2026-12-21)

- Check that the release actually contains every part a component needs before planning around
  it: OpenShell 0.1.13's notes look complete, but its Docker driver is gone. Search the issue
  tracker for the exact error message first.
- "No outbound route" is not "no outbound channel": test DNS separately. Masquerade off still let
  Docker resolve outside names. A dead resolver (`--dns 127.0.0.1`) closes it and keeps container
  names working.
- A synthetic DNS answer is not proof of no upstream query. Read the resolver code, or watch the
  upstream, before relying on it.
- Keep private inputs off command lines: argv lands in process lists, container metadata and the
  sandbox manager's own records. Upload files instead.
- A killed CLI client can leave its sandbox running. Delete in `finally`, and reap by name prefix
  at start-up.
- When a fake model's script runs out, its default reply can be a valid answer. Make the script
  long enough that the test checks what it claims.

## P8 (2026-12-21)

- Keep admin and data authority in different processes and database roles, and make the
  policy loader refuse a policy that mixes them: then a mistake fails at start-up, not in use.
- Keycloak binds refresh tokens to the client that received them; a test that refreshes another
  client's token fails for the right reason. Test refresh with the same client.
- Playwright empties its `test-results` folder at start: keep harness files elsewhere.
- A textual "who imports httpx" check also sees type-only imports; export the type from the
  module that really makes the requests.
- Build the UI without inline scripts or styles, so the CSP never needs `unsafe-inline`.

## Stabilization (2026-12-21)

- A command chain ending in `| tail` hides a failing exit status; use `set -o pipefail` before
  any check that gates a commit.
- Tests that shift a clock forward leave rows dated in the future (job events) that later runs
  still see: give such tests fresh users or names.
- The MCP SDK's low-level server does not validate tool results against `outputSchema`: the
  gateway does it itself now. A schema nobody checks drifts (R20 showed it).
- Starlette runs plain (non-async) endpoints in a thread pool; an `async def` handler that calls
  the database blocks the whole loop, and the viewer shares the gateway's loop.
- Counting test functions understates parametrized suites; count with `pytest --collect-only`.
- Capability descriptions are capped at 300 characters and fail only when the definition is
  built; the coder's write-permit guard test caught one before a gateway start would have.
- Git plumbing (`ls-tree`, `cat-file`, `read-tree`, `apply --cached`, `write-tree`, `commit-tree`,
  `update-ref <ref> <new> ""`) reads and commits without hooks, filters, fs-monitors or touching
  the working tree; `update-ref` with an empty old value refuses to move an existing branch.
- `str.splitlines()` also splits at form feeds and other separators; diffs must split at `\n` only
  or they will not apply.
- A helper named `test_*` imported into a test module is collected by pytest as a test.
- Tests that create external state must delete it: 902 Qdrant collections left by service and
  device runs exhausted Qdrant's open-file limit ("Too many open files", seen as
  `QdrantError` at gateway start). The `scratch_collection` fixture and `drop_collection` now
  remove each test's collection.
- Job requests are canonical JSON, which refuses floating-point numbers: store intervals as whole
  milliseconds.
- A vision model loads on its first request (108 s cold on the GB10): warm it when a live session
  starts, or every early frame is skipped behind the load.
- Sandbox answers are capped at 16 KB: anything returning many items must trim by dropping items,
  not only by shortening text (five real feeds at 30 items each overflowed it).
- Column-level grants: a new column needs its own `GRANT INSERT (...)` for the app role, or every
  insert fails with a ProgrammingError (migration 0019).
- No NVIDIA DGX Spark playbook uses Kubernetes (all Docker, @ c2de3cef): K3s's and NVIDIA's own
  Kubernetes docs are the references. On GB10 use `k8s-device-plugin` v0.17.4 or later (older
  releases exit on unified memory); the GPU Operator adds nothing on DGX OS (driver and toolkit
  are preinstalled), and K3s registers the `nvidia` runtime class by itself.
- kube-proxy turns on `route_localnet` for every interface unless
  `--iptables-localhost-nodeports=false`: check host sysctls before and after installing an
  orchestrator. The CNI port mapper still sets it on the pod bridge alone, for 127.0.0.1 host ports.
- Pod Security Admission levels forbid every host port, even 127.0.0.1: a ValidatingAdmissionPolicy
  (CEL, GA since 1.30) expresses MCP-PEL's own stricter rules, and the API server enforces them for
  every creator. Test it with Jobs that each break one rule and read the FailedCreate events.
- `k3s kubectl` as a non-root user warns about the root-only `/etc/rancher/k3s/config.yaml`; point
  `K3S_CONFIG_FILE` at an empty file to silence it.
- An execution grant lives only as long as the job's lease (seconds). Code that checks a grant's
  time window later (a confined step) needs the worker's latest re-authorized grant
  (`pel_core.jobs.worker.current_grant`), or everything after the first lease is refused.
- Landlock (ABI 4 and later) can restrict TCP connect and bind by port but not by address; seccomp
  can restrict `socket()` by family and type. Together: "TCP to this port only, no UDP or UNIX
  sockets". Landlock cannot block connecting to a pathname UNIX socket (the Docker socket), so
  `AF_UNIX` must be refused by seccomp.
- GitHub CI runs on x86 and ARM64: tests that need aarch64-only confinement must skip off
  aarch64, or the x86 job fails (it did from E5a to final stabilization).
- `docker save` of a digest-only image on the overlay2 store keeps the config digest (image id)
  but not the registry manifest digest: tag it under a local name (`mcp-pel.local/...`) and pin
  that name and the image id instead.
- A text search used to splice code can match inside a longer name (`ASK = ` inside
  `SUBMIT_MOCK_TASK = `): anchor on line starts.
- Run the shared adapter contract on every real adapter class, not only the mock: it found Ollama
  raising a raw transport error when its server was down (2026-12-23).
- Never keep two copies of an enum (the ask result's intents): derive one from the other, or a
  new value makes every result invalid. The output check and incident system caught this one.
- Keep each database role to one purpose: granting a second function to the aggregate role would
  have ended "a bug on the aggregate path cannot read a record". Add a role instead.
- A scanner finding nothing is not a clean result: report "not analysed" when it recognises no
  packages.
- Generated reports overwrite hand-written judgement: keep an `## Assessment` section when
  regenerating, or it is lost.
- An engine created at startup must be disposed on close and on a failed probe, or leaked
  connections surface as a warning in whichever test runs next.
- A gateway started with no `PEL_ENABLE_*` switches offers only the core tools (10 for an
  analyst); start it with the features on before a Mac check. A Claude Code session keeps its old
  tool list until it restarts, and its model may refuse a request without calling the server, so
  check the audit log, not the host's answer.
- A new job capability must be added in eight places, or a test or the worker refuses it:
  `jobs.pools.JOB_CAPABILITIES`, `pools/worker_pools_v1.toml`, `jobs.worker.JOB_MEMORY_MIB`,
  `gateway.job_tools.JOB_POLICY_NAMES` and `_shape`, `forecast.CAPABILITY_APPS`, the step
  permission map in `sandbox.adapter_executor.APPS` (if it calls a model), the app's manifest
  capabilities, and a write permit in `policies/private_writes_v1.toml`.
- `run_confined` returns the module's `result` and raises `SandboxFailed(<code>)` for any
  refusal: tests expect the exception, not an `ok: false` document.
- Landlock's read-only rule has no execute right: a confined step that must run one program gets
  an `executables` rule for that file and its dynamic loader only.
- The synthetic PNG font (`pel_core.media.synthetic`) has 15 letters and no digits; device tests
  that read text from an image must use words made of them.

## F2 (2026-12-24)

- `trtllm-serve serve --help` needs `--gpus all` even to print: the package imports `libcuda` at
  start-up. Inspect options in a `--network none` container with the GPU.
- On GB10, size TensorRT-LLM's KV cache with `kv_cache_config.max_tokens`, not the free-memory
  fraction: the page cache makes "free GPU memory" small and variable.
- TensorRT-LLM with `--reasoning_parser` forces thinking before guided JSON; for structured
  output leave the parser out and send `chat_template_kwargs: {enable_thinking: false}`.
- Turn on `enable_chunked_prefill` or prompts above `max_num_tokens` get a 400.
- The manifest `version` must be `X.Y.Z`: a release candidate tag goes in the comment.
- Adding an application touches: the adapter, manifest, profile (and its hash list), the
  executor's `APPS` and `_adapter`, `STEP_LIMITS`, the orchestration `PROFILES`, the gateway's
  registration, the contract test's `DEVICE_ADAPTERS`, the manifest test's `REAL`, and the
  outbound-HTTP inventory in `tests/security/test_test_only_code_paths.py`.
- Compare engines on the same weights: Qwen4 on Ollama was 3x faster than Qwen3-8B on
  TensorRT-LLM because of the model (3B active parameters), not the engine.

## W1 (2026-12-24)

- A new browser app on the gateway: a Keycloak client in `tools/keycloak_setup.py` `WEB_APPS`
  (web origins come from the URL, not a path strip), a registry row in `pelctl seed-dev-registry`,
  a `build_*` like `build_viewer`, a mount in `gateway/app.py`, a `tailscale serve` path (owner).
- Give a web app the `external_safe` recipient profile when it should see what MCP hosts see; the
  `managed_viewer` profile only where raw content is shown to a person.
- Tailwind v4 with `@import "tailwindcss" source("./")` scans only that folder; other pages'
  CSS is untouched by `@tailwindcss/vite`. Dark mode by class: `@custom-variant dark (...)`.
- The CSP allows no inline styles: no `style={...}` in the workspace (a unit test checks).
- Session listings use a separate random handle; never show or accept the cookie value.
- Starlette routes with the same path and different methods work (partial match falls through).

## W2 (2026-12-24)

- A browser feature that runs or shows a result calls `GatewayService.call` with the person's
  context; never read job rows or results directly. Store only a job reference, never content,
  so ADR-0032's live-grant check applies every time it is shown.
- Chromium in this Spark's Playwright build returns a Promise from `scrollIntoView` (and other
  scroll methods): a React effect written `() => el.scrollIntoView()` returns it and React fails
  at unmount ("destroy_ is not a function"). Give every effect a block body.
- To debug a workspace page by hand: start `tools/browser_harness.py`, map the tailnet name with
  `tools/host_rules.py` (`--host-resolver-rules`), and build with `vite build --minify false` for
  readable stacks. Use `console/node_modules/.bin/*` only; `npx` may download.
- The harness's stand-in Ollama answers a chat with images as live vision, any other chat with a
  fixed Markdown text (with markup and a link the page must show as text).
- SQL with optional parts: write one fixed statement with `CAST(:x AS type) IS NULL OR ...`, not
  fragments joined at run time (ruff S608, and easier review).

## W3 (2026-12-24)

- A model-proposed structure (triples) is untrusted: validate its shape with a closed schema,
  then check it against the source text deterministically before storing it.
- Store per-document derived data (graphs) keyed by document and filter by
  `DocumentRegistry.visible` at every query; deleting a document must delete them (documents are
  soft-deleted, so `ON DELETE CASCADE` alone never fires).
- The workspace calls ordinary tools through one allowlisted relay (`WORKSPACE_TOOLS`) rather
  than one route per tool; add a tool there only when the page needs it.
- Persistent synthetic data across runs: services and browser tests must not assume they are
  alone (filter by their own ids, delete what they make).
- `Contract` is strict: parse model JSON with `strict=False`, as the jobs do.

## W3 video (2026-12-24)

- Check what a pinned image already has before asking for a new one: MCP-PEL's ComfyUI 0.28.2
  had every core Wan node and PyAV with libx264 (`docker run --rm --network none --read-only
  --entrypoint sh <image id> -c 'grep ...'`), so video needed model files only.
- Hugging Face repositories get renamed (`Comfy-Org/Wan_2.2_ComfyUI_Repackaged` answers 307 to
  `Comfy-Org/Wan-2.2`); take sizes and LFS SHA-256 from `api/models/<repo>/tree/<revision>/<path>`
  and download with `resolve/<revision>/` so the bytes match the pinned revision.
- A confined step cannot (and should not) re-hash large model files: verify them in the control
  plane's compatibility check before the app starts, and let health check identity.
- Every artifact-shaped output schema lists media types: adding one to the store means adding it
  to `list_artifacts` too, or the gateway's output check refuses the whole list.
- Hashing 18 GB on this Spark's NVMe takes about 9 s.
- Never run another test suite while a device test runs: any gateway that takes control (the
  services tests, some unit tests) ends this user's leftover confined steps
  (`pel_core.sandbox.cleanup.end_leftover_steps`), which kills the device test's step; it then
  fails as `adapter_step_bad_output` (found 2026-12-24 during the video run).
- After a power cut, the journal ends up to a minute early (it flushes every few minutes): the
  last journal line of the 2026-12-25 freeze was 02:08:44, the fsynced recorder ran to 02:09:30.
  Use `tools/hardware_watch.py` for the last moments, never the journal's last line.
- A new GPU pool must say `uses_gpu = true` in the pool file, or the heat guard does not hold it.
- Regenerate `docs/schemas/adapter-manifest.schema.json` with `json.dumps(schema, indent=2,
  sort_keys=True)`: unsorted output rewrites the whole file.
- A nested manifest model that holds a set must be `strict = False` (TOML gives lists).
- `make certify` names a new adapter's missing registration places; run it before the suites.
- The job state machine has no queued -> succeeded edge: a reused job (D1 cache) is inserted
  already finished with one `reused` event instead of moving through states.
- A capability may get `reuse_seconds` only if it is replayable; the pool file refuses otherwise.
- The pinned MCP SDK is 2.x: `FastMCP` is now `mcp.server.mcpserver.MCPServer`; tool results
  carry `structured_content`.
- The confined steps' seccomp denies `socket()` but not `socketpair()`, so an asyncio event loop
  and stdio child processes work inside a step with no network.
- A child started inside a confined step inherits Landlock, seccomp and rlimits; give the step an
  `executables` rule for the resolved interpreter and the loader only.
- A test that requests an approval must use inputs unique to the run: an identical pending
  request is reused, and after many runs it falls outside `list_my_approvals`' newest 50.
- W5: a persistent indicator marked `role="status"` breaks every test that looks up the page's
  one `getByRole("status")`; mark always-on badges as a labelled `group` and keep `status` for
  messages.
- W5: to test "asked only from a click", fake `Notification.permission` as `default` until the
  fake `requestPermission` runs; starting at `granted` means the page rightly never asks.
- W5: a live session's lifetime starts after the model load (`LiveFrames.start_clock`), so a
  90 s cold load does not eat the person's minutes; `seconds_left` is null until then.
- Services tests share one database: a test that queries across a person's data (graphs merged by
  name, newest-50 lists) must clear its own earlier runs first or use names unique to the run.
- W6: a Starlette app mounted inside another answers an unhandled error with its own bare 500
  before the outer app's middleware sees it; put `Middleware(FailClosed)` inside every app.
- W6: `await request.body()` reads everything a client sends; use `pel_core.web.body.read_limited`
  (declared length checked first, stream cut off at the limit). `json.loads` raises
  `RecursionError`, not `ValueError`, on deep nesting; use `load_json`.
- W6: PostgreSQL text and JSONB cannot hold NUL; the gateway refuses it before any handler, and
  workspace text uses the `Plain` validator. `hmac.compare_digest` raises on non-ASCII `str`;
  compare client text with `pel_core.web.session.same`.
- W6: browser tests sign in at the tailnet name, which the Spark does not resolve: run them with
  `BROWSER_HOST_RULES` from `tools/host_rules.py` (as `make test-browser` does), or every test
  times out waiting for the Keycloak form.
- W6: services tests that loop over the relay hit the per-session budget (40, then 10 a second);
  retry on 429 rather than treating it as a difference from MCP.
- W6: a flex child with `flex-1` does not shrink below its widest content; give content columns
  `min-w-0`, and use `minmax(0,1fr)` for grid tracks holding inputs.
- AP1: a registry revocation is final for every role but `pel_migrator`; tests that revoke the
  synthetic app restore it with the migrator engine in a fixture's teardown.
- AP3: `list_my_jobs` and friends give times to the second; a cursor of (time, id) skips a job that
  changes twice in one second. Keep the signatures already returned at the newest time.
- AP3: an audit record's `capability` must be an identifier; record a scope refusal under the
  action it guards (`workspace_conversations`), not under the scope name, or the audit write fails.
- A client for MCP-PEL's own applications is made with `pel_core.loopback.client` only: the library's
  default reads `/etc/ssl` and proxy settings, and a confined step may read neither.
- A new worker pool also needs a migration: `pel.jobs.pool` has a CHECK list (0037 is the example).
- A services test that adds rows under a per-person limit (notes, files) must delete them, or a later suite fails
  when the synthetic person reaches the limit.
- A confined step started without a systemd scope counts all of this user's processes. Never judge such a
  failure while another suite is running: repeat it on a quiet machine first.
- A job that can call a model belongs in a pool with `uses_gpu = true`, also when only some of its inputs need
  one; `tests/unit/test_heat_guard.py` names the jobs that may run without the guard.
- `pdftoppm` can decode a JPEG without an image library: wrap it in a one-page PDF (`DCTDecode`) and use `/Rotate`
  for the EXIF orientation. Its PNG passes `sanitize_png`.
- A forced output format can spoil what a vision model reads (ADR-0049). Use one only when code needs the structure,
  and compare with and without it on real pages; a scripted model cannot show this.
- Tests share the owner's database: anything measured from it must leave the test clients out (`TEST_CLIENTS`).
- Identical unfinished requests share one job, also across tests: give each services test its own words.
- Look inside a native wheel for bundled code before trusting its licence field (`strings`, then the upstream build files).
- A browser converts any sound file to WAV for free (`OfflineAudioContext`); nothing on the Spark has to decode MP3.
- Record at the microphone's own rate and resample afterwards: Firefox refuses a microphone in a 16 kHz audio context.
- `pel_core.sandbox.runner` and `pel_core.jobs` import each other: import `pel_core.jobs` first in a script or test.
- A processor-only model heats the same board: its pool needs `heat_guard = true`.
- Policy descriptions have a length limit; one that is too long fails the whole policy set, in every test.
- Never run the offline suite beside the services suite: its clean-up tests look at every process of this user and can end
  the other suite's running step (`bad_output`). The browser, services and offline suites run one after the other.
- Measure heat once a second during the work, with the longest realistic input: a reading after it, or a short sentence,
  misses a peak that lasts five seconds (speech: 67 °C noted, 83 °C real).
- To run cooler on the GB10, choose the efficient cores, not fewer threads: two threads on fast cores reached 84 °C, eight
  on efficient cores 53 °C. Set the affinity before the sandbox hides `/sys` and before any thread starts.
- Each onnxruntime thread reserves address space: eight threads broke a 3 GiB `RLIMIT_AS` on a 98 s recording.
- "It worked" from a person is checked against the audit log before it is recorded: the first report had no trace.
- Cutting slow work into parts only helps if each part is made faster than the one before it is used up. Measure the fixed
  cost of a part first (speech: 2 s to load the model), and size parts by what is still waiting, not by the last part.
- A job can be finished in the same call that starts it (execution cache). Any code that starts a job and waits for it must
  handle a finished state in the first reply.
- A background script's exit code says nothing if its steps never ran: check that each step wrote its own log.
- A job's request may hold no decimal number (receipts refuse floats): use whole milliseconds or a JSON string.
- Compare a changed prompt with the old one on the real model in the same session, and re-run the older scenarios: a scripted
  model cannot show either.
- Benchmark the planner with the gateway's own request settings (`QWEN4_NO_THINKING`): with thinking left on, a wrong wording
  looked right. Read the plans themselves before calling a miss unsafe, or an expectation right.
- Wording alone moved the planner's mistakes from one question to another. Give a new kind of request its own category, and put
  the rule that must hold into code.
- Pause between model questions until the board is below about 66 °C; a benchmark without pauses reaches 85 °C.
- Never write the current year into an expected result: a test of the coming days broke on 31 December.
- Work too hot to run in one go can be paused: hold the container still, but also stop it from queueing GPU work ahead
  (`CUDA_LAUNCH_BLOCKING=1`), and let it run only about a second before looking again. Three seconds were already too long.
- A test's pretend clock must not depend on the code under test calling it: when that code gives up, the test waits forever.
- Look at a made picture or video, not only at its size: a valid MP4 can show almost no movement.
- Every way a stored result can leave needs the same check: repeating a call, waiting for it and fetching it are three ways.
- Approvals: lock the row in one statement and decide in a second one. One statement with `FOR UPDATE` still decides on the
  snapshot from before the wait.
- Run services tests alone: a starting gateway ends every confined step of this user, so unit tests beside it fail.
- Prove a regression test on the old code in a separate `git worktree`, with `PYTHONPATH` pointing there.
- An "unclosed connection" warning shows up in a later test than the one that caused it.
- A list with a small `maxItems` in an output schema breaks when a tool is added. Add a test that counts the real entries.
- Test each optional tool argument by leaving it out when a **plan** calls the tool: `parse_arguments` fills defaults only for
  direct calls.
- Services tests sign in as the same people. Text now lives in PostgreSQL too, so `scratch_collection` also removes the
  documents a test made; without that the next test finds them.
- A new planner tool goes into `EXTENDED` only. `MEASURED` is pinned by digest: change it only with a PEL-Bench run.
- Cards on one screen that need the same list use `shared()` (`console/src/workspace/tools.ts`), not `tool()`: each extra card
  otherwise adds calls to every refresh, and the session's request limit is reached.
- "The first 200" of something needs an order. Without one, a new document can wait behind hundreds of old ones.
- Compare two start scripts by running both with a fake `docker` that writes down its arguments (`tests/unit/test_vllm_switches.py`).
  It shows the exact command, which reading the script does not.
- vLLM's arguments can be checked without a GPU: run its own parser in the pinned image with the two compiled modules stubbed, the
  platform set to CUDA and the real model folder mounted read-only. It finds wrong names, not wrong results.
- A speed claim from another project is a list of things to measure. Look first at what our own image supports: most of it was there.
- A digest over `model_dump(mode="json")` of a model with a `frozenset` changes with every process (Python orders sets by a random
  seed). Use `pel_core.schemas._base.contract_json`, and test digests in new processes with different `PYTHONHASHSEED`.
- A label such as `getByRole("button", { name: "Ask" })` in Playwright matches every name that contains it ("New task"). Use `exact: true`.
- A browser test that fails with an open voice session makes the next voice tests fail too. Read the first failure first.
- A model picks a tool better from a list with short references (`F3A9C1`) than from 32-digit ids, and the reference can be checked.
- When a list in a prompt is cut, say so. The model otherwise takes the nearest listed value as if it were the only choice.
- Keep some test questions back while tuning instructions, and ask them once at the end.
- Qwen4's own deliberation (`</think>`) can end up inside a value of a structured answer. Drop such a value.
- Use the finished screen with the real model before calling it done. Scripted tests passed while an attached text file could not be read.
- Say in the tool list what a tool does **not** know. A rule at the top of a long prompt helped less.
- Long compiles on this Spark: run them on the slower processors only (`taskset -c 0-4,10-14`). Four CUDA compilers took the board to 85 °C
  on all processors. On these it mostly stayed near 57 °C, with short peaks of 80 °C (`deploy/voicechat/cool/cool-compile`).
- When the board is hot, look at every core (`/proc/stat`) next to the seven zones. With the GPU at 60 °C, one spinning core was heating it.
- Read whether a program sets an environment variable itself before relying on yours. `OMP_WAIT_POLICY` was overwritten, `GOMP_SPINCOUNT` was not.
- Two busy fast cores of one group (5-9 or 15-19) heat one spot. Use one of each group.
- A speech server also sends silence. Count the first *audible* sound, or a delay looks better than it is.
- A loaded model is not a ready one: Ollama's first real request took 39 s, later ones 1 to 5 s. Time the first question after a start.
- A git worktree needs its own `.venv` (path file and script headers). With the main one, confined steps quietly run the main folder's code.
- A test that repeats a question gets the cached answer for an hour (ADR-0041). Put a random word in it when the test looks at the model.
- Since a new job wakes the workers, a test that cancels must keep the model held until the state says `canceled`.
