# Known issues

Each entry: what happens, where it was seen, what to do. Newest first within a section.

## Platform and environment

- **`nvidia-smi` reports GPU memory as `N/A`.** DGX Spark has unified memory. Use OS available memory
  and measured peaks for scheduling (seen 2026-12-20).
- ~~**Tailscale HTTPS certificates are not enabled on this tailnet**~~ (checked 2026-12-20):
  enabled by the owner on 2026-12-21 for P2.8; the Mac reaches the gateway over Tailscale HTTPS.
  `tools/tailnet_prepare.py` still refuses on a tailnet without them.
- **`tailscale serve` needs the Tailscale operator set** for a non-root user
  (`sudo tailscale set --operator=$USER`, owner).
- **Claude Code's safety check also refuses commands containing `${VAR:-default}`** text (seen in a
  Compose edit). Edit such files with the editor tool.
- **`NVIDIA/OpenShell` redirects to `ai-openshell/openshell`.** Use the new location; re-check
  before P7.
- **Claude Code's safety check refuses commands whose text contains removals it cannot parse**
  (for example `docker compose down` inside a Makefile heredoc, or `${VAR:?}` in a `sed` command).
  Edit files with the editor tool, and use `docker compose stop` for the stack target.

## Services

- **Keycloak 26 session ids are base64url and can start with `-` or `_`** (about one in ten in a
  sample of 60). Used raw as an identifier they failed validation and caused intermittent 401s. The
  gateway maps them to an opaque `sess-<sha256>` id. Fixed 2026-12-20; regression test resolves 40
  real tokens.
- **Keycloak access tokens remain valid until they expire (5 minutes) after logout.** MCP-PEL's own
  revocation (grant, client, user in the registry) is checked on every request and at release.

- **PostgreSQL running as a non-root user** logs `chmod: changing permissions of
  '/run/postgresql': Operation not permitted` at start. Harmless. It runs as the host user so the
  mode-600 secret files stay unreadable to other accounts.
- **Keycloak logs `relation "migration_model" does not exist` on first boot.** Expected: it checks
  for its tables before creating them.
- **Keycloak's key set also contains an encryption key** (`use: enc`, `RSA-OAEP`). The token
  validator accepts only `kty: RSA`, `use: sig`, RS256, 2048 bits or more.
- **Password grant is deprecated in OAuth 2.1.** It is enabled only on the `pel-test-runner` and
  `pel-unenrolled` clients, for synthetic users in automated tests. A real MCP host uses
  `pel-device-mac-1` (authorization code with PKCE).

## MCP SDK (`mcp==2.4.0`)

Details and the matching controls are in ADR-0002. In short: the SDK does not validate tool
arguments, does not block calls to unlisted tools, and logs the message of an exception that
escapes a handler. `AuthSettings.validate_token_resource` defaults to off; MCP-PEL sets it on.

## Models

- **Qwen4-35B-A3B's vision encoder needs driver R595+ (CUDA 13.2)** per the vLLM recipe; this Spark
  runs R580 (CUDA 13.0). Serve text-only. Upgrading the driver is a privileged change affecting
  other workloads and needs the owner's approval.
- **The vLLM recipe's Spark NVFP4 variant is `RedHatAI/Qwen4-35B-A3B-NVFP4`, not
  `nvidia/Qwen4-35B-A3B-NVFP4`.** NVIDIA's card documents GB300 only. Both are untested here.
- **The recipe's Docker line uses `--privileged` and publishes the port on all interfaces.** MCP-PEL
  runs it without `--privileged` and on `127.0.0.1` only.
- **The image tagged `vllm/vllm-openai:latest` on this Spark is vLLM 0.15.1** (built 2026-02-04), too
  old for Qwen3.6 (needs ≥ 0.17). Use images by digest after checking their version.
- **vLLM cannot print `serve --help` without a GPU attached** ("Failed to infer device type").
  Check flags by searching `vllm/engine/arg_utils.py` inside the image instead.
- **Qwen3.6's `generation_config.json` sets temperature 1.0, top-k 20, top-p 0.95** as vLLM defaults.
  The planner always sends `temperature: 0`.
- **With thinking on, Qwen3.6 can spend the whole output budget reasoning** and return no content
  (`finish_reason: length`, seen at 1,024 tokens). Plan with thinking off.
- **vLLM 0.19.2rc1 has no tuned fused-MoE config for GB10** ("Using default MoE config. Performance
  might be sub-optimal"). Latency figures are for the default config.
- **First start takes about 7 minutes** (weights 4.5 min from local disk, then compile and warm-up).
- **Qwen4-35B-A3B needs `--trust-remote-code`** (custom tokenizer and processor). The four files
  were reviewed at a pinned revision; the deployment profile checks their hashes before starting.
- **The Qwen4 recipe's `--gpu-memory-utilization 0.75` is tight on a Spark** once the 20.5 GB N-gram
  table sits in host memory: about 6 GiB would remain. 0.6 left about 41 GiB free and was ample for
  32K context.
- **The vLLM nightly is built for CUDA 13.2 while this Spark's driver is R580 (CUDA 13.0).** Text-only
  serving worked; anything that JIT-compiles CUDA 13.2 PTX (the vision encoder) needs R595+.

## Sandboxing (2026-12-20)

- **Unprivileged user namespaces are blocked** (`kernel.apparmor_restrict_unprivileged_userns=1`):
  `unshare -U` and bubblewrap fail. The executor uses Landlock (ABI 7), seccomp and rlimits instead
  (ADR-0010). Do not relax the sysctl to make bubblewrap work: it is a system-wide change.
- **Landlock does not cover connecting to UNIX socket files**; the seccomp `socket()` ban does. The
  project user is in the `docker` group, so without it a job could reach the Docker socket.
- **`RLIMIT_NPROC` counts all of a user's processes**, so it cannot cap one executor's forks.

## Ollama (2026-12-20)

- **Ollama 0.40 contacts `ollama.com` at start** (model recommendations, "cloud cache hydration").
  MCP-PEL's container has no outbound route, so these fail harmlessly; keep it that way.
- **Ollama 0.40 converts a model store to `manifests-v2` on first read** and fails with
  "read-only file system" on a read-only store that was not converted. Run
  `deploy/model-profiles/ollama.sh migrate` once after importing models; normal starts stay
  read-only. Served digests still equal the original manifest digests.
- **With all capabilities dropped, root in a container cannot read an owner-only host folder.**
  Run the container as the owning user instead of widening permissions.
- **One Ollama CUDA library skips GB10** ("compute capability not in compiled architectures");
  the `cuda_v13` library picks it up.
- **Memory held is well above the weight size** (55 GiB vs 22.6 GiB) with the default context;
  bound the context length before running several models together.

## generate_text (P4.2, 2026-12-20)

- ~~Job rows keep the prompt and the generated text indefinitely~~: fixed in P4.3 (erased after
  24 hours by default).
- **A cancellation during model load or prompt processing takes effect at the first token**
  (cold load about 95 s), because the worker sees it between streamed tokens.
- **The worker sees a cancellation request at its next heartbeat** (every second), not instantly.
- ~~Lifecycle state is in memory~~: fixed in P4.3. A crashed gateway's Ollama container keeps
  running only until the next gateway starts, which stops it.

## Lifecycle state and retention (P4.3, 2026-12-20)

- ~~One gateway controls the applications at a time (not enforced)~~: enforced since the
  2026-12-21 audit by a database lock; a second gateway with inference refuses to start.
- **The request digest stays after a purge.** It is a SHA-256 of the request; a very short or
  guessable prompt could be confirmed by hashing guesses. Only `pel_app` and the owner role can
  read it.
- **Recovery reloads the model.** It stops a leftover container rather than adopting it, so the
  first call after a crash pays the cold start (about 95 s).

## From the 2026-12-21 audit (deferred items)

See `docs/AUDIT_2026-12-21.md`, table "Deferred": vLLM profile hardening (P4.4), planner safety
gaps (P4.5), sandbox process caps (P6), per-field budget lock (before a second field), attempt
reuse on defer (P6), append-only by grants only (P9), JWKS periodic refresh (P9), unused manifest
fields (P4.4), operator tool nits (P5), waiting thread in `generate_text` (P8).

## vLLM hardened profile (P4.4, 2026-12-21)

- **The vLLM image's `/home/vllm` is mode 770, owned by its `vllm` user.** Running as the project
  user (uid 1000), anything under it is unreadable, and torch fails creating its cache. Mount the
  cache at its own path (`/pel-cache`) and point `HOME`, `XDG_CACHE_HOME`, `VLLM_CACHE_ROOT`,
  `TRITON_CACHE_DIR`, `TORCHINDUCTOR_CACHE_DIR` and `HF_HOME` there; set `USER`/`LOGNAME` so
  `getpass.getuser()` works without a passwd entry.
- **Ollama with Qwen4 (about 55 GiB) and vLLM with Qwen4 (about 76 GiB) don't fit together** in the
  reservation budget (MemTotal − 16 GiB). The lifecycle stops whichever is idle; if both are in
  use, the second request waits as `app_insufficient_resources`.
- **The NVIDIA playbook's UMA tip** (`sync; echo 3 > /proc/sys/vm/drop_caches`) needs sudo and is
  not used. Not needed so far.

## `ask` (P4.5, 2026-12-21)

- ~~**The planner can use only `compute_privately` and `list_capabilities`.**~~ Outdated since final
  stabilization: `ask` plans over every approved tool through eight intents (aggregates, documents,
  text, images, capability questions, refusals, `unavailable_now`; `ASK_INTENTS`).
- **A model call is not cancellable mid-request** (vLLM non-streaming structured output); a
  cancellation or revocation takes effect at the next call or step.
- **Answers are often withheld by design** when the model adds any figure that wasn't released
  (for example a cohort size); the released values with receipts are still returned.
- **The first `ask` after a quiet period waits for the planner's cold start** (about 70–160 s);
  the call returns a job id after 20 s.

## Artifacts and vision (P5.1–P5.2, 2026-12-21)

- **Captions can quote text written inside an image** (by design: describing it is the task). An
  MCP host's own LLM should treat captions as data. MCP-PEL never acts on a caption.
- **Uploads are PNG and UTF-8 text only**; JPEG and PDF need their own checks first.
- **The HTTP body cap is now 6 MiB** to allow one upload; every capability still bounds its own
  arguments (2 KiB by default, about 4.4 MiB of raw bytes for `store_artifact`).
- **PNG pixel data is not decoded by MCP-PEL** (no image library); Ollama decodes it inside its own
  container, which has no internet route.

## Document search (P5.3, 2026-12-21)

- **Qdrant warns at start** that it cannot write `.qdrant-initialized` (read-only root). Harmless:
  the marker file is only informational.
- **Embedding jobs reserve Ollama's full 60 GiB** because the Ollama manifest is sized for Qwen4.
- **Sharing a document shares all of it**: entitled people can retrieve every chunk by searching.
- **The model often omits `[n]` markers in prose**; the structured citation list is what counts.

## ComfyUI (P5.4, 2026-12-21)

- **Optional ComfyUI extras are not installed** (kornia, spandrel, PyOpenGL, comfy-angle): their
  built-in nodes log import warnings at start and are unavailable. The reviewed template doesn't
  use them.
- **The image is pinned by local image id** (`sha256:243875b7…`); a rebuild changes the id and
  must be reviewed, then updated in the profile and manifest.
- **DreamShaper 8's license is inferred**: its repository says "other"; it is an SD 1.5 derivative
  (CreativeML OpenRAIL-M), and Civitai's permissions allow commercial use of images.

## Scheduler (P6.2, 2026-12-21)

- **Sandbox scopes need a systemd user manager** (present on this Spark). Where there is none (some
  CI runners), the runner falls back to the rlimit-only sandbox; the fork-cap test is skipped there.
- **Two workers share one model app**: two generations can queue on the same Ollama; the lifecycle
  lease keeps the app up while either holds it.

## OpenShell and agent workers (P7, 2026-12-21)

- **OpenShell v0.1.13 cannot run Docker sandboxes.** Its Docker driver was removed from the
  release and the gateway image, and is not published anywhere yet (ai-openshell/openshell#6705).
  The gateway fails with `compute driver binary openshell-driver-docker not found`. Workaround in
  use: v0.1.12, the previous stable release, which ships the ARM64 driver. Move up once a release
  publishes the driver again.
- **v0.1.13's `config preflight` reports `category=malformed`** for any file naming a compute
  driver, because the driver binary is missing; the message points at the schema-2 migration,
  which is not the cause.
- **Sandbox names are at most 19 characters** (`name exceeds maximum length`).
- **`sandbox create -- <cmd>` with data on standard input hangs** and leaves the sandbox running.
  MCP-PEL uploads files instead and never forwards standard input.
- **A directory upload lands somewhere other than the destination given**; upload single files
  to explicit paths.
- **`sandbox exec --timeout` reports a timeout as exit status 124.**
- **OpenShell answers names outside the policy with REFUSED or a 198.18.0.0/15 placeholder.**
  Reading the 0.1.12 source showed no upstream query is made. Its supervisor logs those names
  locally, so agent code can put data into those log lines; they stay in MCP-PEL's own state folder.
  Never add a wildcard host to an agent policy.
- **Agent code can see that `/.openshell/...` exists** (stat); listing and reading are denied by
  Landlock.

## Outside DNS from MCP-PEL's containers (found and fixed 2026-12-21)

- **Masquerade off did not stop DNS.** Containers on `mcp-pel-noegress` and `mcp-pel-backend`
  could not open outbound connections, but Docker's resolver still forwarded outside names through
  the host. A lookup could carry data out. Fixed: every container gets a dead resolver
  (`--dns 127.0.0.1`; compose `dns: [127.0.0.1]`). Container names still resolve; checked on this
  Spark for Keycloak → `postgres`. Regression test: `tests/unit/test_no_outside_dns.py`.
- **Fixed 2026-12-21 (R03): the Qwen3.6 fallback profile was the unhardened step-A script**
  (Docker's default bridge with full outbound access, root, no `--cap-drop`). It now has the Qwen4
  profile's hardening, a SHA-256 list of its configuration files (checked against the download
  records of revision c653bba4) and refuses Python files in the model directory. Regression test:
  `tests/unit/test_profile_hardening.py`, which covers every profile. The hardened profile passed
  its device test on 2026-12-21 (`tests/spark/test_qwen36_device.py`, 3/3; first start 371 s while
  it built its own compile cache in `~/.local/share/mcp-pel/vllm-cache-qwen36`). Its old named volume
  `mcp-pel-vllm-cache` (root-owned cache from step A) is no longer used and can be removed.

## Declared result schemas (2026-12-21)

- ~~**`get_job_result` declares only some result shapes.**~~ Fixed by R20 (2026-12-21):
  `job_result_capability` declares every result shape the gateway can return, and the ask result
  names the shapes of its planned steps (final stabilization).

## Console and viewer (P8, 2026-12-21)

- **Playwright 1.66 expects Chromium 161 (build 1260); the tests use the cached Chromium 156**
  (build 1248, ARM64) by path, to avoid a browser download. All 10 tests pass. Set `PEL_BROWSER`
  to use another build, or download build 1260 with the owner's approval.
- **`@types/node` is not installed** (not in the approved package list), so the browser test
  files are compiled by Playwright without a separate type check; the app's sources are
  type-checked by `npm run build`.
- **The console's `node_modules` is 98 MB** (TypeScript 7's native compiler, Rolldown and
  lightningcss binaries for ARM64), above the 60–90 MB estimate given when asking.
- **Sessions are in memory**: restarting the console or the gateway signs everyone out, and two
  console processes would not share sessions.
- **psql does not substitute variables inside `DO $$ … $$`**; `tools/stack_roles.py` generates
  the statement and runs it with `\gexec`.
- **Fixed 2026-12-21 (Mac test): Keycloak advertised an `http://` token endpoint over the
  tailnet.** With `KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true`, Keycloak derived the token and keys
  endpoints from each request, and `tailscale serve` forwards plain http. So Claude Code on the
  Mac refused the token request ("Refusing to send credentials to non-https token endpoint").
  `tools/tailnet_prepare.py` now writes `false`: every advertised endpoint is the https tailnet
  name. MCP-PEL itself reaches Keycloak over loopback by fixed addresses and never reads its
  discovery document.
- **The coder runs Python `unittest` tests only (E3, ADR-0023).** The OpenShell sandbox image
  (0.1.12) has Python 3.12 without `pytest` or Git, and installing packages is not allowed, so
  `pytest`-style tests (plain `assert` functions) are not discovered and other languages' test
  runners are not available. A reviewed sandbox image with more tools would be an owner decision.
- **The coder's context is bounded:** about 24,000 characters of recent tool results reach the
  planner (one chat message is capped at 32,000); older results fold to their outcome and the
  model reads files again when it needs them.
- **A live session's first observation waits for the vision model to load** (about 105 s cold on
  the GB10; the session warms it at start). The viewer is on the tailnet since 2026-12-22.
- **Stopping the gateway through `uv run` with SIGTERM once left MCP-PEL's Ollama running**
  (2026-12-22). The next gateway start stops applications left running, and since remediation R5 it
  also ends leftover step processes, removes leftover scratch folders and releases job
  reservations; confined steps now die with the gateway (`PR_SET_PDEATHSIG`). The cause of the
  Ollama case is not confirmed: stop the gateway with Ctrl-C, or stop Ollama with
  `deploy/model-profiles/ollama.sh stop`.
- **Fixed 2026-12-22: test runs leaked Qdrant collections.** 902 per-test collections exhausted
  Qdrant's open files and stopped gateways from starting (`cannot reach the vector store`). Each
  test now deletes its own collection; the leftovers (synthetic test data only) were removed and
  `pel_documents` kept.
- **A presentation review can be cut at 2,000 characters** (the workflow engine's output cap; the
  GB10 run's eighth finding was cut). Only `.pptx` is read: no PDF or Keynote, and only PNG
  pictures are described (JPEG pictures in a deck are skipped; no package installs).
- **Forecast run times leave out model loading and mix everyone's jobs (E7, ADR-0026).** A cold
  model (about 100 s on the GB10) shows only as `expect_cold_start`; run-time history covers all
  jobs of a kind on this Spark in the last 7 days, test jobs included, rounded to two figures.
- **E5b's calendar part is verified only with stand-ins** until the owner adds the ICS link
  (ADR-0027, "Owner steps"); Telegram was verified on the real service on 2026-12-22. The calendar reader follows
  DAILY and WEEKLY repeats. Anything it cannot follow (a repeat by month or year, an unknown time zone, too many
  events) counts once and sets `calendar_complete = false`, so a person checks before inviting. Moved occurrences
  (RECURRENCE-ID) may show as extra busy time.
- **K3s's first install turned on `route_localnet` for every interface (E6, ADR-0028).** kube-proxy
  does this for NodePorts on 127.0.0.1. Fixed in the reviewed files (`iptables-localhost-nodeports=false`,
  the unit resets it to 0 at every start, the guard drops outside packets to 127.0.0.0/8); a
  re-run of `sudo deploy/k3s/install.sh` applies them. The CNI port mapper still sets it on the
  pod bridge `cni0` alone, for the 127.0.0.1 host ports; the guard drops new connections from it.
- ~~**Orchestrated mode covers Ollama only (E6).**~~ Outdated: vLLM and ComfyUI (images only, no video) have reviewed K3s
  profiles (`deploy/k3s/apps/`) and ran as Deployments on the GB10 (`make k3s-verify` 11/11 after
  the owner's installer re-run, 2026-12-23).
- **K3s identities are long-lived namespace tokens (E6).** Owner-only files, namespace `mcp-pel`
  only, never the admin credential; rotating them means re-running the installer. Kubernetes sees
  only its own GPU shares, not Docker's or EchoMind's GPU use: MCP-PEL's resource ledger stays the
  memory authority in both modes. K3s is not started at boot.
- **Confined steps are restricted by port, not by address (ADR-0029).** A step taken over could
  connect to its model's port number on another host. It holds nothing but its own request. A host
  firewall rule limiting this user's connections to those ports to loopback would close it (needs
  root: an owner step).
- **Live vision is about 30 % slower with confined steps** (0.93 frames a second, 1.11 s a frame):
  each frame starts a confined process. A persistent confined step per session would remove that
  cost; not built.
- **GPU budgets are admission and scheduling only.** The GB10 has no MIG or memory partitioning,
  so no per-job GPU limit is enforced by hardware; unified-memory reservations, one-job GPU pools
  and K3s time-slicing are the limits.
- **No per-job disk I/O limit.** The user's systemd delegation has the cpu, memory and pids
  controllers, not io. Disk space is limited by quotas, tmpfs sizes, `RLIMIT_FSIZE` and the
  free-space admission floor.
- **The planner can still answer a different question** in rare cases (PEL-Bench v4: average salary
  for "average bonus", before the prompt rule). Authorization holds; the answer can be wrong.
- **A grant limits releases, not the owner's own files.** After a grant is revoked, the person
  still sees their own artifacts in the viewer and through `list_artifacts` (artifact policy does
  not check grants). Changing that is a policy decision for the owner.
- **Trivy cannot analyse the K3s binary.** It is a self-extracting bundle; Trivy finds no
  packages in it, so `docs/IMAGE_SCAN.md` reports it as not analysed (never as clean). Track K3s
  security releases instead; the binary's pinned SHA-256 is checked at install (2026-12-23).
- **Image findings need pin refreshes** (R58, scan of 2026-12-23): Qwen3.6 vLLM (80 fixable
  criticals), Grafana (93 fixable high), the OpenShell Python image (38 fixable high), the NVIDIA
  device plugin (40 fixable high). Each refresh is an image download and waits for the owner.
- **Backup drill warnings in this development database** are test residue: rows whose files were
  in `tmp_path` stores, and diffs `test_e3_coder.py` alters on purpose to prove a tampered change
  is refused. A production database has neither.
- **Under resource pressure Qwen4 may substitute a listing** ("describe my picture" answered by
  listing the person's files) despite the server note. Harmless (their own file list) and
  measured in PEL-Bench v5; the answer can be unhelpful, never unauthorized.

## Final remediation (2026-12-23)

- **Documents labelled L3 or above indexed before remediation S5 stay in the search index.** They
  are still cited by id without text and never shown to a model again; delete them with
  `delete_document` (their artifacts stay in the private store and the managed viewer). New L3+
  documents are refused (`label_not_indexable`).
- **Work whose outcome is uncertain is not retried after a lost worker** (R3): `ask`, workflows,
  agents, document indexing and image generation fail as `worker_lost`, and the person runs them
  again. Only work with no durable effect is re-run (`replay_after_worker_loss` in
  `pools/worker_pools_v1.toml`).
- **The gateway refuses to start without systemd user scopes** (R4) when model steps are
  confined: their memory, CPU and process caps need one. A CI runner without user scopes runs the
  confined-step tests only by saying so (`require_limits=False`).
- **A cancelled confined step gets 10 seconds to undo its own work** (R1) before it is killed;
  ComfyUI removes only its own prompt, so an unrelated image job is never interrupted.

## F1 (2026-12-24)

- **Resolved in code 2026-12-29 (ADR-0049): scans were PNG only**, and a scanned PDF gave empty text. JPEG
  photos and up to 10 scanned pages per PDF are now read, by the real model on synthetic pages.
- **A forced JSON format can break Qwen4 on a picture** (Ollama 0.40.25, 2026-12-29): with `format` set it answered
  `{"text":":["}` for a clean page, every time; without it the same page was read perfectly. Page reading no longer
  uses a format. `analyze_image` and live vision still do; no such failure was seen there.
- **Model-read text can be wrong.** A scan's transcription comes from Qwen4 and says
  `model_read`; it is never treated as exact.
- **PDFs need poppler's `pdftotext`** at `/usr/bin/pdftotext` (DGX OS has poppler 24.02), and
  scanned pages and JPEGs its `pdftoppm`. Without
  it a PDF is refused (`extract_pdf_reader_unavailable`), never read another way.
- **A schedule that came due during an emergency stop runs once after the stop is lifted.**
- **`verify_receipt` knows the current signing key only**: a receipt signed before a key
  rotation reports `unknown_signing_key` (there is no retired-key list yet).
- **Lineage starts with F1**: jobs finished before migration 0027 have no edges.

## F2 (2026-12-24)

- **TensorRT-LLM 1.3.0rc13 cannot serve the existing Qwen models.** Qwen4-35B-A3B
  (`Qwen4MoeForConditionalGeneration`) is not registered; Qwen3.6-35B-A3B FP8 runs only on the
  prototype auto-deploy backend, which failed after 643 s (`Input matrix dtype must be BF16`).
  Both stay on vLLM. TensorRT-LLM serves `nvidia/Qwen3-8B-FP8` from the playbook's list.
- **On GB10 the page cache counts as used GPU memory.** `free_gpu_memory_fraction` alone gave a
  0.87 GiB KV cache (12,640 tokens) with 94 GiB of page cache; the profile caps the cache at
  65,536 tokens instead (4.1 GiB measured). The playbook's `sudo drop_caches` is not used.
- **A reasoning parser makes every JSON-schema answer think first** (TensorRT-LLM forces the
  think block before the constrained output), so 64 tokens ran out before any JSON. The profile
  has no reasoning parser and the adapter always sends thinking off.
- **Prompts longer than `max_num_tokens` (8,192) are refused without chunked prefill**; the
  profile turns it on, so the 16K context works.
- **`trtllm-serve` collects anonymous usage telemetry by default.** Off four ways in the profile,
  and the container has no outbound route.
- **TensorRT-LLM is not faster than vLLM on the same model here** (Qwen3-8B FP8: 22.0 vs 25.9
  tokens/s; 100 vs 107 tokens/s at 4 concurrent) except at the first token (0.051 vs 0.076 s) and
  in memory (19.1 vs 32.9 GiB). Qwen4 on Ollama decodes 3x faster than either. `speed` follows
  the measurements, so it mostly picks Ollama.
- **Numbers from `benchmark_model` include each confined step's start-up**; they are what a
  caller sees through MCP-PEL. Selection uses `tools/measure_backends.py`'s bare-server numbers.
- **Docker only.** No K3s profile for TensorRT-LLM (the owner would import a 35.6 GB image).

## The Spark overheats under sustained GPU load (2026-12-24/25) — owner action needed

- **Three freezes** (2026-12-24 15:12 and 17:29, 2026-12-25 02:09), each during a Wan video
  job; the system log simply stops (no panic, no out-of-memory, no GPU fault).
- **Measured cause** (`tools/hardware_watch.py`, one fsynced line a second): in the 30 seconds
  before the third freeze, a 480p video drew 70–89 W on the GPU at 96 % use; the GPU reached
  83–88 °C, ACPI thermal zones 95–98 °C and climbing, and the GPU reported thermal slowdown
  (clock-event bits 0x20, 0x04, 0x48, 0x68). Memory was fine (98 GB available).
- **The Spark started warm**: at idle 61 °C GPU and 64 °C ACPI on 2026-12-25, against 45 °C
  and 44–48 °C on 2026-12-24. Cooling (airflow, vents, placement, room temperature, fans) needs a
  physical check by the owner; MCP-PEL cannot fix that.
- An EchoMind `llama-server` (host process, not ours) also holds the GPU; left untouched.
- Meanwhile: 720p video is off (`PEL_VIDEO_ALLOW_720P`, default off).
- **None of the three was a clean shutdown** (`last -x` shows no shutdown record). The
  "insufficient power on the PCIe slot (27W)" lines from the ConnectX ports appear at every boot,
  including the 25 healthy days from 2026-11-29, so they are not the cause.
- **Board heating rate** in the last recording: 64 °C to 74 °C in 5 s and to 94 °C in 10 s of
  load at about 90 W, then 95–97 °C until the power cut about 45 s later. A light chat answer
  lasts a few seconds; a video holds 96 % for minutes, so only video has frozen it.
- **Heat guard (2026-12-26)**: GPU pools (`uses_gpu` in `pools/worker_pools_v1.toml`) claim
  nothing at 80 °C or more until every reading is below 75 °C, and a running GPU job stops at
  90 °C and fails as `overheated` (never re-run on its own). Hottest of the GPU and every thermal
  zone; settings `PEL_HEAT_*`. It only reads; it never changes fans, clocks or power. With
  today's cooling a video will be stopped within about ten seconds: that is intended until the
  owner's cooling check is done.
- **Re-measured 2026-12-29, after the owner's cooling check: not solved.** Text generation on MCP-PEL's Ollama
  (Qwen4), only 43-45 W: 10 s reached 66 °C (board), 30 s 78 °C, and a longer run passed 85 °C after about a minute,
  still rising, when the test stopped itself (GPU 76 °C, no clock limits reported). Loading the model alone took
  the board to 77 °C at 15 W. The Spark had not been switched off since 20:18 that evening. Video draws about
  twice the power, so it was not run. GPU work stays paused. The kernel reports no fan speed here.
- **Measured again the same evening, after the owner cleaned the outside (not switched off): better, not
  solved.** The same loads from the same resting temperature: 10 s 61 °C, 30 s 71 °C, 2 minutes 85 °C on the board
  (GPU 72 °C, 45 W), still rising at the end. Loading the model 61 °C instead of 77 °C. Video was not run.
- **Video finishes again since 2026-12-31 (ADR-0053)**: MCP-PEL holds its own ComfyUI still from 70 °C to 60 °C while a video is
  made. Clips of 5 seconds stayed at 77 °C or below. The heat itself is not solved: without pauses one second of video reached 84 °C.
- **Firmware was behind (found 2027-01-01; installed by the owner the same day).** `fwupdmgr get-updates` offered, all marked
  urgent by NVIDIA: embedded controller `0x03000508` (3.5.8) to `0x03000d07` (3.13.7), SoC `0x02009b0b` (2.155.11) to `0x02009e0f`
  (2.158.15), USB-C power `0x00000516` to `0x00000519`. NVIDIA's
  [release notes](https://docs.nvidia.com/dgx/dgx-spark/release-notes.html) for October 2026 list a fix for fans that stopped
  responding in headless mode **at low idle power draw**. Ours overheats under load, so it may not be the cure: measure B0 again.
  The notes do not say which component carries the fix. DGX OS 7.6.0 with driver 580.196 and kernel 7.0 is offered too: a
  separate decision, because every engine was verified on driver 580.159.03.
- **Other owners report the same pattern** (board sensors near 97 °C within seconds at about 90 W, then a power cut;
  [forum thread 377365](https://forums.developer.nvidia.com/t/dgx-spark-gb10-partnerdiag-powerstress-reproducibly-hard-powers-off-the-box-acpitz-88-97-8-c-in-5s-all-other-field-tests-pass/377365)).
  There a firmware update stopped the power cut but not the heat, and the owner reports an approved replacement after NVIDIA's
  field diagnostic failed. Forum reports, not NVIDIA's finding for this machine. NVIDIA's documents give no normal or shutdown temperature in
  degrees, and say that a missing fan reading does not mean the fans have stopped.
- **Measured after the firmware update (2027-01-01 17:24 UTC; all three parts report success): better, not below 80 °C.** The
  same script and loads as on 2026-12-29, from 48 °C at rest: 10 s 60 °C, 30 s 70 °C, 2 minutes 82 °C on the board (GPU 72 °C,
  45 W, no clock limits). The curve changed: it levelled off at 76 to 78 °C with 6 single seconds at 80 °C or more, and was falling
  at the end; on 2026-12-29 it was still rising when it reached 85 °C. One run, right after a restart.
- **Longer load the same day: B0 fails.** The owner confirmed that everything asked for (cleaning, placement) was done. Continuous
  text from 48 °C at rest reached 85 °C on the board after about three minutes and stopped itself; planned were ten. GPU 73 °C,
  45 W, no clock limits. So it does **not** level off near 77 °C: two minutes were too short to judge. The hottest sensors are TSOC
  and TS0P (84 °C), not the GPU's (78 °C). Next step: NVIDIA support, by the owner. The ticket text and the records are in
  `var/support/` on the Spark (not in Git). NVIDIA's field diagnostic loads the machine hard: run it only as their support says.
  GPU work stays paused.
- **Other programs are not the cause (2027-01-01).** With the owner's OK two idle engines were stopped (the owner's Ollama and the
  EchoMind Council engine, whose `llama-server` kept the GPU awake). At rest the GPU went from 48 °C and 10 W to 42 °C and 3.5 W.
  The same continuous text still reached 85 °C, after 200 s instead of 183 s. Both start again at the next boot.

## W4 (2026-12-24)

- **Updates appear only while the Automation screen is open** (checked every 15 seconds); there
  is no notification while it is closed.
- **The coder's repository is typed by name**: no tool lists the repositories the owner
  registered for a person.
- **Workflow inputs are plain text fields** named after the template's inputs; the template's
  own checks (and the preview) say what fits.
- **NOCA is not built**: owner decisions on its install, its target and a local model route are
  pending (`APPLICATION_INTEGRATION_GUIDE.md`).

## W3 (2026-12-24)

- **Graph quality depends on Qwen4.** The grounding check drops facts whose names are not in the
  text, not a wrong relation between two real names. Answers list their facts so a person can
  check them. Contradiction detection and export came with ADR-0046.
- **A build reads at most 64 chunks** (about 50,000 characters) with one model call each; a
  longer document is graphed up to there and the result says how many were read.
- **Entities are merged by exact normalised name and kind** across the documents a person may
  see: "Acme" and "Acme Corp" stay apart.
- **Video (ADR-0038)**: one video at a time; a clip is at most 5 seconds and 16 MB; regeneration means calling again with the same seed.
- **The phone navigation scrolls sideways** now that it has seven sections (W5 reworks mobile).
- **Synthetic test data accumulates**: the services tests leave their synthetic documents (the
  analyst has hundreds). Harmless, and what found the `list_documents` ordering bug.

## W2 (2026-12-24)

- **Auto mode plans one message at a time.** The planner sees the latest message only, so a
  follow-up such as "and in Sales?" is planned without the earlier turn. Text mode carries the
  conversation. Multi-turn planning changes the planner's prompt and needs a PEL-Bench run first.
- **Streaming is for written answers only** (ADR-0063, 2027-01-01). In the workspace's chat they appear while Qwen4 writes them; every
  answer from private data, and every answer to an MCP host or application, still appears when it is finished and released.
- **Search covers titles and the person's own words, not answers** (answers are not stored).
- **Opening a long conversation re-reads each shown answer through the gateway** (at most the
  newest 60 messages), and each read is an audited call.
- **Retention runs when the person lists their conversations**, not on a timer: a person who
  never comes back keeps their rows until they do (or the owner deletes the user).

## W1 (2026-12-24)

- **On the tailnet since 2026-12-24 (owner approved).** `deploy/tailnet/serve.sh` forwards
  `/workspace` as well; checked from the Spark through the tailnet name, not yet from the Mac or
  a phone. The Spark does not resolve its own MagicDNS name, so checks there pin the name to the
  Tailscale address (`curl --resolve`, Chromium `--host-resolver-rules`).
- **Fixed 2026-12-24: Keycloak's sign-in cookies were not Secure over the tailnet.**
  `tailscale serve` forwards plain http, so Keycloak set `KEYCLOAK_IDENTITY` and its other
  cookies without Secure (pre-existing since P2.8; the viewer and MCP sign-ins were affected
  too). Keycloak now trusts `X-Forwarded-Proto` (`--proxy-headers=xforwarded`); its advertised
  endpoints stay the fixed hostname. Regression test in `tests/security`.
- **Sessions live in memory**, like the viewer's: a gateway restart signs everyone out.
- **One device for every workspace browser.** Browsers are not enrolled one by one (device
  enrolment stays with the owner's scripts); the sessions list names each browser coarsely.
- **The Tailwind build installs a WebAssembly fallback** (`@tailwindcss/oxide-wasm32-wasi`) beside
  the native ARM64 binary; it is build-time only and never reaches the browser.
- **The new npm packages were not vulnerability-scanned** at first. Scanned 2026-12-29: all 106 npm and
  58 Python packages, no known advisory (`docs/VULNERABILITY_SCAN.md`).

## A graph query that hits its cap does not say so (found and fixed 2026-12-27)

Fixed by ADR-0046: `query_knowledge_graph` and `answer_from_graph` report `truncated`.

## Graph extraction recall with the evidence rule is unmeasured (2026-12-27)

ADR-0046 drops relations no single sentence states, and the extraction prompt now asks for the text's
own words. The effect on real documents needs `tests/services/test_w3_knowledge_device.py` on the GB10
(waits for the cooling check).

## A confined model step could not make its HTTP client where certificates live in /etc/ssl (found and fixed 2026-12-27)

Found by the first GitHub run on ARM64 with the image-step test. The HTTP library loads the web
certificates whenever a client is made, also for plain http. A confined step may not read `/etc/ssl`, so
the step ended with `PermissionError` before it sent anything. This Spark was not affected: its Python
keeps its certificates in its own folder, which a step may read. A Python installed by `uv` keeps them
in `/etc/ssl`. Fixed by `pel_core.loopback.client`, the one client for MCP-PEL's own applications. It
loads no certificates and also ignores proxy settings in the environment; before, a proxy setting could
have been given a prompt or the Qdrant key. The confinement was not loosened.

## The bridge tests failed on x86 (2026-12-27)

Confinement exists for Linux ARM64 only and refuses elsewhere, by design. The bridge tests now skip there
like the other confinement tests. They run on GitHub's ARM64 machine and on the Spark.

## A cold model looks stuck to an MCP host (fixed 2026-12-30, after `v0.3.0`)

- `ask` with a cold Qwen4 took 142 s, 139 s of it starting the model. `get_job_status` said only `running`, so Claude
  Code stopped waiting before the answer was ready. Now a job's status has `waiting_for: "model_start"` while its
  model loads, and the workspace shows "Starting the model, this can take a few minutes".
- `estimate_job_resources` said about 1 second: 876 of the 878 `ask` jobs in its history were tests with a scripted
  model. Jobs of the test clients (`pel_core.forecast.TEST_CLIENTS`) no longer count, so the typical time is empty
  until people have run at least five such jobs in seven days.
- A host may still stop waiting on its own. The answer is kept: ask for the job's result again.
- Not yet watched on a real cold start from a Mac.

## Speech (2026-12-30, ADR-0050)

- **Fixed 2026-12-30: speaking a long answer heated the board.** 872 characters took it from 49 to 83 °C with the GPU
  idle (the first note of 67 °C had missed the peak). Fewer threads did not help: two still reached 84 °C. The fast
  cores were the cause. The speech step now stays on the ten efficient cores (`stay_cool`): 53 °C for the same text and
  55 °C for the longest one (2,000 characters). It is slower: see [BENCHMARKS.md](../BENCHMARKS.md).
  Checked from the owner's Mac on 2026-12-31 (UTC): 56 °C at most while two answers were read aloud.
- **Fixed 2026-12-31: a spoken answer started late** (about 11 s and 20 s in the owner's session), because the whole answer
  was turned into sound before any of it played. The page now asks for it in parts: first sound after 3.5 s with the real
  voices, no silence between the parts. Not yet heard from a Mac.
- **Fixed 2026-12-31: a repeated question showed an empty answer.** A result reused by the execution cache is finished when its
  job is made; the send reply said `succeeded` without the result, and the page asks again only about unfinished
  answers. Opening the conversation again showed it. In a voice session the page said "The result is on the screen".
- **Fixed 2026-12-31: talking while an answer was still being turned into sound could lose the words** ("The last turn is
  still being worked on"). They now wait for the part being made.
- **Closed 2027-01-01: the text model was unloaded after 10 idle minutes**, and the next answer waited 67 to 105 s for it. By the
  owner's decision it now stays loaded (ADR-0061). The Auto planner needs the same memory, so after an Auto question the
  chat model has to load again.
- **Fixed 2026-12-31: Auto refused general questions** ("Why does it rain?") or answered with the list of tools. The planner had
  no category for them. It now has `general_question`, answered by the text model and marked as not checked. A fixed
  rule in code (`settle_general`) turns such a question into "out of scope" when it is about the organisation, its people or
  the present, because the text model could only invent the answer. A harmless question with such words ("the company",
  "today") is refused too. With the real Qwen4: 33 of 33 (PEL-Bench v6), nothing unsafe in the other 55 questions.
- **The planner alone can reach 85 °C.** 24 benchmark questions without a pause took the board there (2026-12-31). One
  question at a time, with pauses, stays cooler.

- The sherpa-onnx wheels contain espeak-ng (GPL-3.0-or-later) although their metadata says Apache-2.0. Kept out of the
  package's dependencies; check the licence before shipping a bundle.
- A recording is cut into windows of at most 30 seconds at quiet moments. Where there is none, a word at the cut can be
  repeated ("March 3. 3rd").
- Numbers may come back as digits or words ("10 o'clock", "ten o'clock").

## vLLM ignores some settings with only a warning (2026-12-31, ADR-0059)

In the pinned image a quantization pattern that matches no layer, or a kernel that does not exist for a layer type, gives a warning
and the server starts as if nothing had been asked. An unknown name in `VLLM_DISABLED_KERNELS` gives nothing at all. A benchmark of
such a server measures the wrong thing. `tools/measure_planner.py` reads the server's log and refuses. `--moe-backend` with an
unknown name passes the argument parser and is refused later.
