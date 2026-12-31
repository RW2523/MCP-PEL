# Application integration guide

How every application, model runtime or tool gets into MCP-PEL. It combines the owner's
playbook-first workflow (`CLAUDE.md`) with blueprint section 12. Nothing in this file is installed;
status lives in `docs/STATUS.md`.

## 1. Before writing any adapter: the playbook-first checklist

| # | Step | Record in |
|---|---|---|
| 1 | Find the official playbook (`NVIDIA_PLAYBOOK_INDEX.md`) and the upstream project | the application record below |
| 2 | Read the complete applicable setup procedure | record: installation |
| 3 | Prerequisites and hardware requirements; check them against `HARDWARE_COMPATIBILITY.md` | record: hardware |
| 4 | Installation, configuration, startup, execution, shutdown | record |
| 5 | Official example code, scripts, containers, API docs | record: API, examples |
| 6 | What can be reused instead of written | record: reuse decision |
| 7 | Troubleshooting and known limitations | `KNOWN_ISSUES.md` |
| 8 | Verification procedure and expected results | record: verification |
| 9 | Licence and version compatibility; pin a digest or commit | record |
| 10 | Adapt to MCP-PEL; the playbook is a reference, not authority | adapter code + ADR if the security model is touched |

Operator approval is still required for every image pull, model download, model-server start or
stop, non-loopback bind, privileged or `sudo` step, and anything that touches existing workloads.
A playbook instruction to run such a step is a reason to ask, not permission.

## 2. The standard adapter contract

From blueprint 12.2, with concrete Pydantic contracts in code. Every adapter provides all of these.
Items marked P3 are built in that phase, when the first adapter beyond the synthetic store exists.

| Concern | Contract | Notes |
|---|---|---|
| Discovery | `discover() -> AdapterManifest` | Static, reviewed manifest in source control. Never scraped and executed |
| Installation status | part of `check_compatibility()` | `registered → recipe_available → not_installed → installed → compatible → validated → running → unhealthy` (blueprint 12.1) |
| Compatibility | `check_compatibility() -> CompatibilityReport` | aarch64, GB10, driver, CUDA, memory, disk, image architecture `linux/arm64` |
| Dependencies | in the report | pinned versions, models present, gated credentials needed |
| Configuration | deployment profile by id | a reviewed profile, never a command string from a model |
| Installation | separate privileged provisioning service | never reachable through `execute` |
| Startup, model loading | `start(profile_id) -> lease_id` | only owned instances; never replaces an existing service |
| API and capability discovery | manifest capabilities + health-gated exposure | a capability is listed only while its backend is healthy |
| Health | `health() -> HealthStatus` | includes model identity verification for inference servers |
| Execution | `execute(capability, parameters, execution_grant)` | grant is short-lived, bound to capability, tenant, job and expiry; caller's token never forwarded |
| Progress | job events (P3) | no private content in progress messages |
| Errors | `ErrorCode` only | upstream errors are never passed through |
| Resources | `ResourceEstimate` | measured minimum, peak and headroom; not weight size alone |
| Cancellation | `cancel(job_id)` | authorized like any call |
| Shutdown | `stop(lease_id)` | only after active leases end |
| Recovery | durable jobs (P3) | idempotency keys, bounded retries |
| Output validation | release guard | typed output schema; worker output carries no authority |
| Policy | gateway | adapters never call the policy engine to skip it, and never bypass ingress or egress |

Adapter package layout (blueprint 12.4): `adapter.py`, `manifest.yaml`, `schemas.py`, `health.py`,
presets, deployment profile, tests, README, source and licence, compatibility artefact. A new
adapter passes the shared contract and security suites on a mock, then a designated test on this
Spark, before it is labelled `device-verified`.

Since D1 (ADR-0040) this contract is packaged as `pel_core.sdk`, with data and secret
declarations in the manifest, a scaffold (`tools/new_adapter.py`) and certification
(`make certify`); the developer guide is `docs/ADAPTER_SDK.md`.

Interaction preference: documented native API → official SDK or library → CLI with a fixed argument
list → NOCA (computer-use agent) only where no programmatic path exists. OpenShell is the candidate
runtime for isolated agent workers (P7).

## 3. Application record template

Copy this section per application. Fill only from sources actually read or tests actually run.

```text
### <application>
Purpose:
Official reference:            (URL)
Repository / pinned revision:
Licence:
Supported hardware (stated):    | Verified on this Spark:
Dependencies:
Configuration:
Installation (approved steps only):
API endpoints:
Startup / shutdown:
Health check:
Example request / response:
Resources (measured):
Known compatibility issues:     (also in KNOWN_ISSUES.md)
Security considerations:
Reuse decision:
Integration status:             proposed | mock-tested | device-verified | unsupported | deferred
Test results:                   (command, date, result)
Lessons:                        (also in DEVELOPMENT_LEARNINGS.md)
```

## 4. Records

### PostgreSQL (P2 control-plane database)
Purpose: registry, policy versions, disclosure ledger, receipts, audit log; synthetic finance data.
Official reference: https://hub.docker.com/_/postgres. No NVIDIA playbook covers it.
Pinned: `postgres:18.7-trixie@sha256:5bf055c7e002b432aea71501b03b09c53097f68e4456a87529efb48637fae579`.
Verified on this Spark (2026-12-20): arm64 image pulled, runs as the host user, healthy, published on
`127.0.0.1:54329` only. Integration status: in use in P2; see `docs/STATUS.md` for test results.

### Keycloak (P2 identity provider, decision D4)
Official reference: https://www.keycloak.org/documentation. No NVIDIA playbook covers it.
Pinned: `quay.io/keycloak/keycloak:26.8.3@sha256:d4b6ba7b426d96b94d4b47d631d6eaa435c86a4857785491522aec92c51bc222`.
Verified on this Spark (2026-12-20): arm64 image pulled, `start` mode on PostgreSQL, healthy on
`127.0.0.1:18080` only. Access tokens: RS256, 300 s, `aud` includes the gateway resource URI only
through the `mcp-pel` client scope. Realm built by `tools/keycloak_setup.py`.

### Cedar (P2 policy engine, decision D3)
Official reference: https://github.com/cedar-policy/cedar (Apache-2.0); binding `cedarpy` 4.12.2
(https://github.com/k9securityio/cedar-py, Apache-2.0), aarch64 cp313 wheel. Verified: installed and
evaluated on this Spark. See `DEVELOPMENT_LEARNINGS.md` for behaviour details.

### Tailscale (network path, decision D2)
Official reference: playbook `nvidia/tailscale` (read 2026-12-20, pinned commit in the index).
It covers installing Tailscale and SSH access. On this Spark Tailscale 1.104.5 is already installed
and running, so none of its `sudo apt` steps are needed. It does not cover TLS for services on the
tailnet; see `KNOWN_ISSUES.md`.

### vLLM (planner serving engine, proposed)
Official references: https://github.com/vllm-project/vllm (Apache-2.0), recipes
https://recipes.vllm.ai/Qwen/Qwen4-35B-A3B and https://recipes.vllm.ai/Qwen/Qwen3.6-35B-A3B; NVIDIA
playbooks `nvidia/vllm` and `nvidia/playbook-vllm` (not read yet; read before P4 provisioning).
Playbook `nvidia/vllm` read 2026-12-20 (its Qwen3.6 section; its Docker lines bind all interfaces
and its cleanup removes images, so neither is used as is). Deployment profile:
`deploy/model-profiles/qwen36-35b-a3b-fp8.sh` (start, stop, status). Health: `GET /health`. API: OpenAI
chat completions with `response_format: json_schema`. Integration through `OpenAICompatibleBackend`.
Status: **device-verified for PEL-Bench** with Qwen3.6-35B-A3B-FP8 (see `MODEL_SELECTION.md`).
P4.4 (2026-12-21): playbook `nvidia/playbook-vllm` read. Planner adapter `pel_core.adapters.vllm`
(manifest `adapters/manifests/vllm-qwen4.toml`), hardened profile
`deploy/model-profiles/qwen4-35b-a3b-fp8.sh` with reviewed hash lists `.code.sha256` and
`.config.sha256`; managed by the lifecycle with eviction. Status: **device-verified** (start,
identity, structured output, eviction). Device test: `tests/services/test_p4_vllm_device.py`.

### Ollama (P4.1, device-verified)
Playbook `nvidia/ollama` read 2026-12-20 (install script and NVIDIA Sync access; not used as is).
Official image pinned by digest; own model copy (`tools/ollama_import.py`, lock file with
digests); one-time `migrate`; profile `deploy/model-profiles/ollama.sh`; manifest
`adapters/manifests/ollama.toml`; adapter `pel_core.adapters.ollama`. API used: `/api/version`
(health), `/api/tags` (identity), `/api/chat`, `/api/embed`, `/api/ps` (memory). Device test:
`make spark-smoke`.

### Qdrant (P5.3, device-verified)
Official image `qdrant/qdrant:v1.20.4-unprivileged` pinned by digest, in `deploy/compose.yaml`
(loopback 6333, API key from `~/.config/mcp-pel/secrets/qdrant.env`, read-only root, no outbound
route). REST API used: `GET/PUT /collections/{c}`, `PUT /collections/{c}/index`,
`PUT /collections/{c}/points`, `POST /collections/{c}/points/query`,
`POST /collections/{c}/points/delete`, `GET /readyz` (health). Client: `pel_core.vector.qdrant`.

### ComfyUI (P5.4, device-verified)
Playbook `nvidia/comfy-ui` read 2026-12-21. Image `deploy/comfyui/Dockerfile` (on the vLLM PyTorch),
profile `deploy/model-profiles/comfyui.sh`, lock `deploy/model-profiles/comfyui-models.lock.json`,
template `deploy/comfyui/templates/txt2img-sd15-v1.json` (SHA-256 pinned in the adapter), manifest
`adapters/manifests/comfyui.toml`, adapter `pel_core.adapters.comfyui`. API used: `GET
/system_stats` (health), `GET /models/checkpoints` (identity), `POST /prompt`, `GET
/history/{id}`, `GET /view` (history-named outputs only), `GET /queue`, `POST /queue` (delete own),
`POST /interrupt` (own running prompt only).

### NVIDIA OpenShell (P7, device-verified; ADR-0017)
Playbook `nvidia/openshell` read 2026-12-21 (dgx-spark-playbooks @ c2de3cef), plus the OpenShell
docs at v0.1.12/v0.1.13 (architecture, gateway configuration, sandbox runtimes, policy schema,
default policy, security best practices) and the 0.1.12 `policy_dns` source.
- **Version:** v0.1.12, Apache-2.0; v0.1.13 has no Docker driver (#6705). Pins in
  `deploy/openshell/openshell.lock.json`: tarball and binary SHA-256s, images by digest
  (supervisor, sandbox runtime, workload `python:3.12-alpine`).
- **Install (operator):** download the five ARM64 tarballs, check them against the release
  checksum files, unpack into `~/.local/share/mcp-pel/openshell/{bin,libexec}`, pull the three
  images by digest, then `uv run python tools/openshell_setup.py install`. That command creates
  the PKI and renders `deploy/openshell/gateway.toml.in`, copies the CLI client certificate and
  installs `deploy/openshell/mcp-pel-openshell-gateway.service` (user unit, not enabled).
- **Start, stop, health:** `make openshell-start`, `make openshell-stop`; `make openshell-verify`
  checks binaries, images, key modes, config, unit, policy hash and the live gateway (`openshell
  status`: Connected, mTLS, 0.1.12).
- **Gateway:** 127.0.0.1:17670, TLS, client certificate from MCP-PEL's CA required, telemetry off,
  no bind mounts, `image_pull_policy = "never"`, 64 processes per sandbox.
- **API used (CLI, fixed argv):** `sandbox create --detach --no-tty --no-auto-providers --policy
  … --memory 256Mi --cpu 1 -- sleep N`, `sandbox upload <name> <file> <path>`, `sandbox exec
  --name … --timeout T -- python3 -I /sandbox/in/main.py`, `sandbox delete`, `sandbox list`,
  `status`. Adapter: `pel_core.agents.openshell`.
- **Policy:** `deploy/openshell/agent-compute-policy.yaml`, no network rules, Landlock hard
  requirement, UID 1500. Pinned by SHA-256 in the adapter.
- **Measured:** about 1.3–1.7 s per computation. Device tests:
  `tests/spark/test_p7_openshell_device.py` (9) and `tests/services/test_p7_agents_device.py`.

## TensorRT-LLM (F2, playbook read 2026-12-24; built and device-verified, ADR-0034)

As built: profile `deploy/model-profiles/trtllm-qwen3-8b-fp8.sh` (+ `.yml`, `.config.sha256`),
adapter `pel_core.adapters.trtllm`, manifest `trtllm-qwen3-8b`, port 8355 on loopback, Docker
only. Differences from the playbook found on the device: KV cache sized by `max_tokens` (the
page cache makes the free-memory fraction tiny on GB10), chunked prefill on, no reasoning parser
(it forces thinking before JSON), telemetry off. Measurements: `docs/BENCHMARKS.md` (F2).
Health `/health`, identity `/v1/models` (`id` only, no `root`), `/metrics` exists but is not
scraped. Start to healthy 76-90 s with a warm cache.

### Playbook notes (read before building)

Source: `nvidia/trt-llm/README.md` in NVIDIA/dgx-spark-playbooks at `c2de3cef` (main identical).

- **Image:** `nvcr.io/nvidia/tensorrt-llm/release:1.3.0rc13` (single Spark). NGC lists it as
  multi-architecture; the arm64 variant is `sha256:4f30c464ead64fb9727a24064b25057dacc07bef848022421108e544c91f0965`,
  19.5 GB compressed (index digest `sha256:2f0b65e1...`). The two-Spark section uses `1.3.0rc5`
  (an inconsistency in the playbook). Newer tags exist (up to `1.3.0rc19`); not evaluated.
- **Serve:** `trtllm-serve "$MODEL_HANDLE" --max_batch_size 64 --trust_remote_code --port 8355
  --extra_llm_api_options /tmp/extra-llm-api-config.yml`, config `kv_cache_config:
  {dtype: auto, free_gpu_memory_fraction: 0.9}`, `cuda_graph_config: {enable_padding: true}`,
  `disable_overlap_scheduler: true`. OpenAI-compatible `/v1/chat/completions` on 8355; the
  playbook names no health endpoint.
- **Playbook practices MCP-PEL will not copy:** `--network host` and `--ipc host`, `HF_TOKEN` in
  the container, downloading weights at start (`hf download`), `sudo` drop_caches, `--restart
  always` Open WebUI, tiktoken files fetched from the internet (gpt-oss). MCP-PEL instead pins the
  image by digest, downloads weights once with approval, serves offline on `mcp-pel-noegress`
  with a dead resolver and loopback-only ports, like its vLLM profiles.
- **Models it lists as supported on one Spark** include `nvidia/Qwen3-8B-FP8` (9.5 GB,
  Apache-2.0, not gated, revision `2cebc4c89e25`), Qwen3-14B/32B FP8 or FP4, Llama-3.1-8B FP8/FP4,
  gpt-oss-20b/120b (MXFP4), Nemotron-3 Nano/Super, Phi-4 variants. No sizes or licences in the
  README; checked on Hugging Face where named here.
- **Memory:** GB10 unified memory; lower `free_gpu_memory_fraction` or batch size on OOM;
  `TRT_LLM_DISABLE_LOAD_WEIGHTS_IN_PARALLEL=1` for load-time OOM.
- **Inconsistencies in the playbook:** prose says port 8000 where the command uses 8355; port
  8356 listed but unused; Open WebUI "port 3000" vs its 8080 URL.
- **On this Spark already:** `nvcr.io/nvidia/tritonserver:26.06-trtllm-python-py3` (arm64, 24.2 GB)
  and EchoMind's own `echomind-trtllm` images. MCP-PEL does not use or change EchoMind's images.


## txt2kg (W3, playbook re-read 2026-12-24 at `c2de3cef`; not adopted as a stack)

Reference for W3's knowledge graph and GraphRAG (owner: mandatory, 2026-12-24). Read:
`nvidia/txt2kg/README.md`, `assets/README.md`, `assets/start.sh`, `assets/deploy/README.md`,
`assets/deploy/compose/docker-compose.yml` and `docker-compose.vllm.yml`,
`assets/deploy/services/ollama/Dockerfile`, `assets/LICENSE`. Not read: `stop.sh`, the app and
other service Dockerfiles, the frontend source (the extraction prompt, chunk size and query code
live there).

- **Stack:** a web app (host 3001), `arangodb:latest` (8529, `ARANGO_NO_AUTH=1`) with an init
  container creating database `txt2kg`, and its own Ollama (`FROM ollama/ollama:0.12.6`, 11434).
  Optional: Qdrant `qdrant/qdrant:latest` plus a local sentence-transformers service
  (`all-MiniLM-L6-v2`, 384 dimensions, cosine; collections `entity-embeddings` and
  `document-embeddings`); with `--vllm`, Neo4j `neo4j:5-community` (`NEO4J_AUTH=neo4j/password123`
  hard-coded, heap 512 MB–2 GB) and vLLM serving
  `nvidia/Llama-3_3-Nemotron-Super-49B-v1_5-FP8`. No image is pinned by digest.
- **Extraction:** default model `llama3.1:8b` on Ollama (pulled by hand:
  `docker exec ollama-compose ollama pull llama3.1:8b`); documents "automatically chunked"
  (size not stated); prompts customisable (where is not stated).
- **Query:** graph traversal in ArangoDB enriches the context, then the model answers. The README
  calls KNN entity retrieval "planned" while `assets/README.md` lists optional graph RAG and
  Qdrant vector search: the two disagree.
- **Network:** `LANGCHAIN_TRACING_V2=true`, `NODE_TLS_REJECT_UNAUTHORIZED=0`, an optional
  `NVIDIA_API_KEY`; where traces go is not stated. The vLLM path downloads its model at first start.
- **Licence:** `assets/LICENSE` says MIT, `start.sh` says Apache-2.0 (they disagree); component
  licences not stated.
- **Spark notes:** "tested and working on DGX Spark"; moved from Pinecone to Qdrant for ARM64; set
  up in 2–3 minutes plus the model pull; switching models can exhaust unified memory (the README
  drops page caches with sudo).

**For MCP-PEL:** reuse the approach (chunk → triples by a local model → graph store → traversal
plus vector retrieval → grounded answer), not the stack. Unpinned images, no database
authentication, a second Ollama, a web UI, LangChain tracing and disabled TLS checks each conflict
with the security invariants. MCP-PEL already has Qwen4 on Ollama (extraction), nomic-embed-text
and Qdrant (vectors) and PostgreSQL. Which graph store to use is the owner's decision (W3).

## Video generation (W3, playbooks read 2026-12-24 at `c2de3cef`; built: ADR-0038)

Read: `nvidia/playbook-comfyui/README.md` (the only Spark one with video),
`assets/scripts/download-models.sh`, `assets/Dockerfile`, the four video workflows
(`wan-text-to-video.json`, `wan-image-to-video.json`, `cosmos-video2world.json`,
`hunyuan-1080p-video.json`); `playbook-video-gen-guide` (LTX-2.3) and `playbook-visual-gen-ai`
(LTX-2) target Windows with GeForce/RTX PRO, not Spark; build.nvidia.com's video page matches the
ComfyUI README.

- **Models (Comfy-Org repackaged files):** Wan 2.1 T2V 14B `wan2.1_t2v_14B_bf16.safetensors`
  (Tier 1) with `umt5_xxl_fp8_e4m3fn_scaled.safetensors` and `wan_2.1_vae.safetensors`; Wan 2.1
  I2V 14B 720p `wan2.1_i2v_720p_14B_bf16.safetensors` plus `clip_vision_h.safetensors` (Tier 2);
  Cosmos-Predict2 14B Video2World 720p 16 fps (Tier 2); HunyuanVideo T2V 720p bf16 (Tier 3).
  Per-file sizes not stated; cumulative tiers about 70, 180 and 230 GB.
- **Workflow defaults:** Wan T2V 1280×720, 81 frames, 16 fps (about 5 s), 30 steps, cfg 6,
  uni_pc; Wan I2V the same at 20 steps; Cosmos 1280×704, 93 frames, 16 fps; Hunyuan 1920×1056,
  49 frames, 24 fps. The four workflows use only core ComfyUI nodes.
- **Memory (stated peaks, not measured on this Spark):** about 80 GB for Wan at 720p, 100 GB
  Tier 2, 120 GB Hunyuan 1080p. No Spark timings are given ("several minutes").
- **ComfyUI:** the playbook pins v0.33.2 in Docker and v0.48.1 for the host (they disagree) and
  clones custom nodes unpinned. **MCP-PEL's own ComfyUI 0.28.2 image already has the needed core
  nodes** (checked 2026-12-24 inside the image, no network): `nodes_wan.py` (`WanImageToVideo`
  and others), `nodes_hunyuan.py`, `nodes_video.py` (`SaveWEBM`, `SaveVideo`, `CreateVideo`),
  model code for Wan, HunyuanVideo, Cosmos and LTX (`lightricks`). No new image or custom node.
- **Licences:** not stated in the playbooks for any video model; check each model card before
  downloading. Weights are fetched at setup by `hf download`, not at run time; no workflow calls
  an external service.
- **Spark notes:** dropping page caches with sudo is the README's answer to memory pressure;
  MCP-PEL does not do that (the lifecycle manager stops idle models instead).

## NVIDIA NOCA (W4, read 2026-12-24; not installed)

Read: the `NVIDIA/NOCA` README and GitHub API (Apache-2.0; releases v0.0.1 2026-12-16 and
v0.0.2 2026-12-23), docs.nvidia.com/noca overview, quickstart requirements, inference and
architecture pages. Not read: the CLI, agent and controller docs.

- **What it is:** "NVIDIA-Labs Open Computer Agent", an experimental research toolkit (arXiv
  2612.29645). A Go CLI `noca`; a Python agent (Pydantic AI; planner, executor, assessor) published
  as `ghcr.io/nvidia/noca` (Linux amd64 and arm64, digests in `agent-image.json`); three target
  controllers over HTTPS (computer :8000, browser :8001 via CDP, terminal :8002); OpenShell
  **v0.1.4** as its sandbox runtime (it downloads it on first `noca gateway start`); a host
  inference router on :8090.
- **Models:** none bundled. Router aliases `noca/planning`, `noca/general` (must accept
  screenshots and forced tool calls), optional `noca/parser` (Omniparser) and a guardrail model.
  The documented path is build.nvidia.com with an `NVIDIA_API_KEY`; a `local` provider takes an
  OpenAI-compatible `--base-url` (Chat Completions). vLLM and Ollama are not named.
- **Target:** a separate machine: a Multipass Ubuntu 24.04 VM (`noca vm create`, Xfce, X11), an
  existing Linux desktop over SSH with an X11 session, a Windows or macOS desktop, or the operator
  machine itself (`vm add local`). Wayland is not supported.
- **Install:** `curl -fsSL .../install.sh | sh` (version pinnable); host needs Docker, Cosign,
  lsof, curl, tar, sha256sum, Multipass (for VMs) and a Secret Service or systemd credential
  backend. Sandboxes pull the agent image from ghcr.io; Linux targets may install Chromium.
- **Safety:** OpenShell network policy per binary, destination and path; tool approvals on by
  default (`--approve-tools` pre-approves); provider keys stay on the host router; transfers
  capped at 1 GiB. The docs state plainly: "Sandbox isolation does not isolate effects performed
  by controllers on that target."
- **Limits:** experimental; one task per sandbox; terminal cancellation may not stop the
  command; controller state is process-local; guardrails reject images; 102 open issues.

**For MCP-PEL (owner decisions needed before any install):** the `curl | sh` installer is not
used (pinned, checked release assets instead, as for OpenShell); its OpenShell v0.1.4 differs from
MCP-PEL's v0.1.12; the target must be isolated from the Spark and from EchoMind (a VM needs
Multipass, a sudo install, or a separate machine); the model must be local (Qwen4 on vLLM through
the `local` provider), never the cloud default; every action goes through the gateway's
authorization and an approval bound to the task.

## Speech: sherpa-onnx, Parakeet, Kokoro (A1, device-verified 2026-12-30, ADR-0050)

- **Upstream:** https://github.com/k2-fsa/sherpa-onnx (2.0.4); models from `csukuangfj` on Hugging Face at the revisions in
  `deploy/model-profiles/speech-models.lock.json`.
- **Shape:** a library, not an application: no adapter, port, health check or lifecycle. `pel_core.speech.engine` starts
  one confined step per piece of work.
- **Needs:** up to 1.8 GiB of memory and four to eight threads per step, on the efficient cores only; no GPU, no numpy.
- **Calls used:** `OfflineRecognizer.from_transducer(model_type="nemo_transducer")` and `OfflineTts` with the Kokoro config.
- **Tests:** `tests/unit/test_a1_speech.py`, `tests/services/test_a1_speech.py`, `tests/services/test_a1_speech_device.py`.
