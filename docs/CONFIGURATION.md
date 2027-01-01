# Configuration

Every setting is a `PEL_*` environment variable, or a line in the owner-only operator file
`~/.config/mcp-pel/pel.env` (read by `Settings.from_operator_file`; refused if anyone but the
owner can read it). [`.env.example`](../.env.example) lists every setting with its default, and a
test keeps the two equal.

## Rules the gateway enforces at start-up

It refuses to start, with one line on stderr and exit status 2, when:

- a `PEL_*` variable it does not know is set (a misspelt setting is a mistake, not a no-op);
- a test-only shortcut (`PEL_ENABLE_TEST_IDENTITY`, `PEL_ENABLE_MOCK_ADAPTERS`) is on in real mode;
- `PEL_STRICT_LOCAL=false` (there is no external fallback to turn on);
- an address is neither `http://127.0.0.1:<port>` nor an `https://…ts.net` Tailscale name;
- the database host is not 127.0.0.1;
- the policy files, workflow templates or agent profiles do not validate;
- the receipt key file is readable by anyone but the owner;
- an enabled feature's backing service is not there (Qdrant, the OpenShell gateway, the issuer's
  signing keys).

The bind address is always 127.0.0.1 and is not a setting.

## Settings

| Setting | Default | What it does |
|---|---|---|
| `PEL_MODE` | `real` | `real`, or `test` for the synthetic in-memory gateway (`make run-dev`) |
| `PEL_STRICT_LOCAL` | `true` | No external model or network fallback; `false` is refused |
| `PEL_PORT` | 8765 | Gateway port on 127.0.0.1 |
| `PEL_CONSOLE_PORT` | 8766 | Operator console port on 127.0.0.1 |
| `PEL_PUBLIC_URL` | unset | The gateway's tailnet URL once P2.8 is on |
| `PEL_ISSUER_URL` | `http://127.0.0.1:18080/realms/mcp-pel` | Keycloak realm (token issuer) |
| `PEL_ISSUER_KEYS_URL` | unset | Where to fetch signing keys if not the issuer URL (loopback) |
| `PEL_DB_HOST`, `PEL_DB_PORT`, `PEL_DB_NAME` | 127.0.0.1, 54329, `mcp_pel` | PostgreSQL |
| `PEL_QDRANT_PORT` | 6333 | Qdrant on 127.0.0.1 |
| `PEL_SECRETS_DIR` | `~/.config/mcp-pel/secrets` | Owner-only service passwords and keys |
| `PEL_RECEIPT_KEY_FILE` | `~/.config/mcp-pel/keys/receipt-ed25519.pem` | Receipt signing key |
| `PEL_ARTIFACT_DIR` | `~/.local/share/mcp-pel/artifacts` | Private artifact store |
| `PEL_ARTIFACT_QUOTA_MIB_PER_USER` | `1024` | Live artifact MiB one person may hold (E1.3); over it, `QUOTA_EXCEEDED` |
| `PEL_ARTIFACT_QUOTA_MIB_TOTAL` | `20480` | Live artifact MiB the whole store may hold (E1.3) |
| `PEL_POLICY_DIR`, `PEL_WORKFLOW_DIR`, `PEL_AGENT_DIR` | `policies`, `workflows`, `agents` | Reviewed policies, templates, agent profiles |
| `PEL_ENABLE_LOCAL_INFERENCE` | false | Ollama tools and the Qwen4 planner (`ask`); starts model containers on demand |
| `PEL_ENABLE_DOCUMENTS` | false | Document tools over Qdrant (needs local inference) |
| `PEL_PLANNER_EXTENDED` | false | `ask` may also plan graphs, summaries, video, sound, agents and workflows (ADR-0058). Leave it off until PEL-Bench has passed with the real model |
| `PEL_PLANNER_OPTIMIZATIONS` | empty | Speed switches for the planner's vLLM server, comma-separated (ADR-0059): `moe_triton` or `moe_marlin`, `trunk_fp8_channel` or `trunk_fp8_block`, `kv_fp8`, `engram_disk`, `mtp` or `dflash2`. Empty is the validated configuration. None has been measured yet: leave it empty |
| `PEL_ENABLE_IMAGE_GENERATION` | false | `generate_image` through ComfyUI (needs local inference) |
| `PEL_ENABLE_AGENTS` | false | `run_agent` (needs the planner and the OpenShell gateway) |
| `PEL_ENABLE_VIEWER` | false | The managed viewer at `/viewer` |
| `PEL_ENABLE_APP_API` | false | The application API at `/api/v1` for owner-registered applications (ADR-0045, [APPLICATION_API.md](APPLICATION_API.md)); this machine's loopback address only |
| `PEL_ENABLE_LIVE_VISION` | false | Live vision sessions (E4, ADR-0024): needs local inference and the viewer; frames come from the person's viewer camera page and stay in memory only |
| `PEL_JOB_LIMIT_PER_USER`, `PEL_JOB_LIMIT_PER_TENANT` | 8, 32 | Unfinished jobs allowed at once |
| `PEL_AGENT_SANDBOX` | `openshell` | Agent computation backend (E3, ADR-0022): `openshell` (container + Landlock, about 1.6 s a run) or `confined` (MCP-PEL's Landlock + seccomp + rlimits as the host user, about 0.08 s). Unhealthy means the gateway refuses to start; no fallback |
| `PEL_CODE_REPOSITORIES` | `~/.config/mcp-pel/coding_repositories.toml` | Repositories the coder agent may copy (E3, ADR-0023). Owner-only, outside Git; missing means no coder; malformed refuses to start. Example: `deploy/coding/repositories.example.toml` |
| `PEL_ENABLE_PRIVATE_APIS`, `PEL_PRIVATE_API_DIR` | false, `private_apis/` | `list_private_apis` and `invoke_private_api` for the reviewed applications in that folder (ADR-0052). A wrong file refuses the start; each application's key is `private_api_…` in the secrets folder, owner-only |
| `PEL_ENABLE_SPEECH` | false | `transcribe_audio`, `generate_audio` and, with the workspace, voice sessions (ADR-0050). Needs the reviewed speech files; the gateway does not start without them |
| `PEL_ENABLE_EGRESS` | false | The egress gateway (E5b, ADR-0027): news feeds, the owner's Telegram chat and calendar link. Off: nothing beyond loopback |
| `PEL_OWNER_EGRESS`, `PEL_TELEGRAM_TOKEN_FILE` | `~/.config/mcp-pel/egress.toml`, `~/.config/mcp-pel/secrets/telegram_bot_token` | Owner-only: the chat and calendar (each bound to one `user_id`) and the bot token |
| `PEL_ISOLATE_ADAPTER_STEPS` | true | Every model, document and image step runs in its own confined process (ADR-0029): cgroup memory, CPU and process caps; Landlock (files, one model port); seccomp (TCP stream sockets only); its own grant check. Off only for diagnosis; the release gate requires it on |
| `PEL_MIN_FREE_DISK_MIB` | 20480 | Admission: below this much free space on the data disk, new jobs (`RESOURCE_QUEUED`) and new artifacts (`QUOTA_EXCEEDED`) are refused |
| `PEL_ENABLE_MOCK_JOBS` | false | Registers the test job tool `submit_mock_task` (service tests and drills). A production gateway offers no test-only tool |
| `PEL_MONITORING_SCRAPE_ADDRESS` | unset | The console also serves `/metrics` (only) on this address, port 9466, for MCP-PEL's Prometheus (ADR-0030). Must be the host's private address on `mcp-pel-noegress` (`deploy/monitoring/monitoring.sh address`); loopback, 0.0.0.0, tailnet and public addresses are refused |
| `PEL_ORCHESTRATOR` | `standalone` | Where applications run (E6, ADR-0028): `standalone` (Docker) or `k3s` (the owner-installed, locked-down K3s; an app without a reviewed K3s profile keeps Docker). In `k3s` the gateway refuses to start unless K3s is ready and its credential owner-only; no fallback |
| `PEL_K3S_APPS_KUBECONFIG`, `PEL_K3S_OBSERVER_KUBECONFIG` | `~/.config/mcp-pel/k3s/apps.kubeconfig`, `…/observer.kubeconfig` | The gateway's narrow K3s identity and the console's read-only one, written by `deploy/k3s/install.sh` (mode 600) |
| `PEL_POOL_FILE` | `pools/worker_pools_v1.toml` | Reviewed worker pools and job priorities (E2, ADR-0021); an invalid file refuses to start. Replaces `PEL_WORKER_COUNT`, which is now refused |
| `PEL_ENABLE_AUTOMATION`, `PEL_AUTOMATION_DIR` | off, `automation/targets` | Browser tasks on the reviewed targets (ADR-0048). Only a **simulated** target exists; no real computer is controlled |
| `PEL_ENABLE_BRIDGE`, `PEL_BRIDGE_DIR` | off, `bridge/servers` | Expose the tools of the reviewed downstream MCP servers (ADR-0043); each tool still needs a Cedar permit |
| `PEL_EXECUTION_CACHE` | on | An identical request by the same person under the same grant, roles, purpose, policy, models and data reuses a recent result (ADR-0041; per capability, `reuse_seconds` in the pool file) |
| `PEL_HEAT_GUARD` | on | GPU pools wait while the Spark is hot and stop before it overheats (`pel_core.system.heat`) |
| `PEL_HEAT_HOLD_C`, `PEL_HEAT_COOL_C`, `PEL_HEAT_STOP_C` | 80, 75, 90 | No new GPU job at `HOLD` or more until below `COOL`; running GPU jobs fail as `overheated` at `STOP` (hottest of GPU and thermal zones) |
| `PEL_HEAT_PAUSE_C` | 70 | While a video is made, its program is held still from this temperature until 10 °C less (ADR-0053). Must be below `STOP` |
| `PEL_JOB_PAYLOAD_RETENTION_HOURS` | 24 | Job requests and results are erased after this |
| `PEL_ENABLE_TEST_IDENTITY`, `PEL_ENABLE_MOCK_ADAPTERS`, `PEL_DEV_TOKEN_FILE` | off | Test mode only |

## What is configured elsewhere, and reviewed

- **Who may do what**: `policies/*.toml` (compiled to Cedar at start-up; ADR-0005, ADR-0019).
- **Which models and images run**: `deploy/model-profiles/*.sh` and their lock files, pinned by
  digest and SHA-256, and `adapters/manifests/*.toml`.
- **People, devices, grants**: MCP-PEL's registry tables. Grants are issued by the owner with
  `pelctl issue-grant <user> --purpose <purpose> --minutes <1-1440> --by <name>` only; they are
  revoked with `pelctl revoke-grant` or from the console's People and devices screen, which can
  also revoke a device. `pelctl seed-dev-registry` creates the synthetic set. Keycloak holds
  sign-in only.
- **Network exposure**: `deploy/tailnet/serve.sh` (Tailscale `serve` only).
