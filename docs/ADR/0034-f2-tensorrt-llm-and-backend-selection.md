# ADR-0034: F2 TensorRT-LLM, the common text operation and measured backend selection

Status: Accepted (2026-12-24). Requirements: `docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 5;
progress: `docs/PRODUCT_ROADMAP.md`. Owner decision (2026-12-24): download the playbook's image
`nvcr.io/nvidia/tensorrt-llm/release:1.3.0rc13` (arm64, pinned by digest) and
`nvidia/Qwen3-8B-FP8` (revision `2cebc4c89e25`, Apache-2.0) and build F2.

## Context

TensorRT-LLM is mandatory. Ollama (Qwen4, text, vision, embeddings) and vLLM (the Qwen4 planner
and the Qwen3.6 fallback) work and must stay. The planner already depends on one model-agnostic
interface (`InferenceBackend`, structured output); `generate_text` was bound to Ollama. The
requirement is a common interface, a measured comparison, selection by task, compatibility,
latency and resources, and four tools, without assuming TensorRT-LLM is always faster.

## Decisions

### 1. TensorRT-LLM as one more reviewed application

- Profile `deploy/model-profiles/trtllm-qwen3-8b-fp8.sh`, the same hardening as MCP-PEL's vLLM
  profiles: image by arm64 digest, project user, all capabilities dropped, no-new-privileges,
  read-only root, process, memory and CPU caps, `mcp-pel-noegress` with a dead resolver, port
  8355 on 127.0.0.1 only, weights read-only and offline, every model file checked against
  `trtllm-qwen3-8b-fp8.config.sha256` (weights included) and no Python file allowed.
- Telemetry off four ways: `--no-telemetry`, `TRTLLM_NO_USAGE_STATS=1`, `TELEMETRY_DISABLED=1`,
  `DO_NOT_TRACK=1` (read in the image's `tensorrt_llm/usage`), on top of the missing route.
- Not copied from the playbook: `--network host`, `--ipc host`, `HF_TOKEN`, downloading at
  start, `sudo drop_caches`, `free_gpu_memory_fraction: 0.9`.
- Options (`.yml`, read-only): KV cache capped at 65,536 tokens. On GB10 the page cache counts
  as used GPU memory, so a fraction alone gave 0.87 GiB; the cap gives 4.1 GiB (59,200 tokens).
  Chunked prefill, because prompts longer than `max_num_tokens` (8,192) were refused without it.
  Guided decoding with xgrammar, and **no reasoning parser**: with one, TensorRT-LLM makes the
  model think before every JSON-schema answer. The adapter therefore always sends thinking off.
- `TrtllmAdapter` is the vLLM adapter's contract (it subclasses it): same start, stop, loopback
  rule, grant check and operations; identity is `/v1/models` listing exactly `qwen3-8b-fp8`.
  It is registered only where its weights and reviewed hashes are present, runs every call in a
  confined step (ADR-0029: Landlock, seccomp, per-step caps, connect-only to port 8355) and is
  Docker-only in both orchestrator modes (a K3s profile would need the owner to import a 35.6 GB
  image; evaluated, not adopted).

### 2. One text operation for every engine

`llm.chat` (`TextRequest` → `TextResult`, streamed so the first token is timed, collected whole
before anything is returned) joins `llm.structured` on `OpenAICompatibleBackend`, so vLLM and
TensorRT-LLM serve both; Ollama's streamed chat now reports the same timings. The suites and
`generate_text` call any backend the same way.

### 3. Measured selection, never assumed

- `pel_core.inference.backends` is the reviewed list of backends (id, application, engine,
  model, precision, role). `deploy/inference/backend_measurements.json` holds what
  `tools/measure_backends.py` measured on this Spark with the fixed suites (an operator step,
  reviewed like a lock file).
- `generate_text` gains `preference`: `quality` (default, and every job written before F2) is
  always Qwen4 on Ollama, never silently a smaller model. `speed` picks, among the text backends
  that are registered and not unavailable: a ready one before a cold one, then the shortest
  estimated time (first token interpolated by prompt length between the two measured prompts,
  plus the output budget at the measured decode rate). An unmeasured backend is never chosen for
  speed; with nothing to choose, the default runs. The result names the model and backend.
- The vLLM planners are not text backends (76–82 GiB, reviewed for planning).
- Measured 2026-12-24 (same prompts, thinking off):

  | | TensorRT-LLM Qwen3-8B FP8 | vLLM Qwen3-8B FP8 (reference) | Ollama Qwen4-35B-A3B Q4_K_M |
  |---|---|---|---|
  | cold start | 76.9 s | 83.3 s | 86.5 s |
  | first token | 0.051 s | 0.076 s | 0.082 s |
  | decode | 22.0 tok/s | 25.9 tok/s | 66.6 tok/s |
  | 4 at once | 100.2 tok/s | 106.8 tok/s | 50.5 tok/s |
  | first token, 10K-token prompt | 1.44 s | 1.52 s | 4.99 s |
  | memory | 19.1 GiB | 32.9 GiB | 53.5 GiB |
  | exact answers / JSON | 7/12, 3/3 | 7/12, 3/3 | 11/12, 3/3 |

  On the same model TensorRT-LLM is not faster than vLLM except at the first token and in
  memory; Qwen4 (about 3B active parameters) decodes 3x faster than the dense 8B model. So
  `speed` picks Ollama for most requests and TensorRT-LLM for long prompts with short answers,
  or when only TensorRT-LLM fits in memory.

### 4. Compatibility with the existing Qwen models (measured)

- Qwen4-35B-A3B (`Qwen4MoeForConditionalGeneration`): not registered in TensorRT-LLM 1.3.0rc13.
- Qwen3.6-35B-A3B FP8 (`Qwen3_5MoeForConditionalGeneration`): only in the prototype auto-deploy
  backend, which failed after 643 s with `Input matrix dtype must be BF16`.
- Both stay on vLLM. Recorded in `docs/references/KNOWN_ISSUES.md`.

### 5. Four tools on the one authorization path

| Tool | Who (Cedar) | What |
|---|---|---|
| `list_inference_backends` | financial_analyst, employee, hr_admin, developer | installed backends behind the caller's tools: engine, model, precision, support label, ready/cold/unavailable |
| `compare_inference_backends` | same | the measured numbers and what `speed` would pick now for a short prompt |
| `benchmark_model` | developer | job: the fixed speed suite on one text backend, through confined steps |
| `evaluate_model` | developer | job: the fixed quality suite (12 exact answers, one with an injected instruction; 3 JSON-schema answers) |

The suites' prompts, sizes and scoring are fixed in `pel_core.inference.suites`; a caller only
names a backend from the reviewed list. Results are numbers. Both jobs run in the `llm` pool at
priority 2 (behind people's questions) under the usual grants, write permits and deadlines.
Loading, configuring or measuring for selection stays an operator step (`tools/measure_backends.py`,
the profiles); nothing over MCP changes which backend `speed` prefers.

## Consequences

- One more 35.6 GB image and a 9.5 GB model on the Spark; nothing runs until a job needs it.
- New measurements need `tools/measure_backends.py` and a reviewed change to the JSON file.
- Adding a text backend: the list in `backends.py`, a profile, a manifest, the executor's `APPS`,
  the step limits, the orchestration profiles, `LABELS` and the result schema's enums.
- Streaming to the caller is not offered: MCP results are released whole after validation.
