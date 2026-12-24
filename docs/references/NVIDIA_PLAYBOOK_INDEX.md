# NVIDIA DGX Spark playbook index

Source: https://github.com/NVIDIA/dgx-spark-playbooks (Apache-2.0), directory `nvidia/`, pinned at
commit `c2de3cef48dad40df22556dec43e08798bcd731e` (listed 2026-12-20 with the GitHub API). 141 directories.

How to read this table:

- **Spark** directories are the original names. **`playbook-` prefix** directories mostly repeat a
  Spark name (both `tailscale` and `playbook-tailscale` exist, with READMEs of 11,209 and 11,501
  bytes). Which one is canonical has not been established; read both before relying on one.
  **Station** directories target DGX Station, not Spark. Do not assume they apply here.
- **Maps to** is this project's plan, not NVIDIA's claim. Nothing here is installed or supported by
  MCP-PEL until `docs/STATUS.md` says `device-verified`.
- **Read** means the README was read in full and its facts were copied into
  `APPLICATION_INTEGRATION_GUIDE.md` or `KNOWN_ISSUES.md`. Read each playbook when its phase starts,
  not before.

The blueprint (sections 19 and 20) holds an earlier inventory of 29 catalog workflows and 74 playbook
entries; this index supersedes it for names and paths.

| Directory | Target | Maps to (MCP-PEL plan) | Read |
|---|---|---|---|
| `playbook-aec-proposal` | playbook- prefix | unmapped | not read |
| `playbook-ai-hub` | playbook- prefix | unmapped | not read |
| `station-ai-skills` | Station | unmapped | not read |
| `playbook-brev` | playbook- prefix | unmapped | not read |
| `station-brev` | Station | unmapped | not read |
| `cli-coding-agent` | Spark | P7 candidate | not read |
| `playbook-cli-coding-agent` | playbook- prefix | P7 candidate | not read |
| `comfy-ui` | Spark | P5 — `generate_image`. **Read 2026-12-21** (venv install and 0.0.0.0 listen not used; adapted to a hardened container) | read |
| `playbook-comfyui` | playbook- prefix | P5.4 image generation; W3 video | **read** (2026-12-24, video sections: `APPLICATION_INTEGRATION_GUIDE.md`) |
| `station-comfyui` | Station | P5 — `generate_image` via approved templates | not read |
| `playbook-connect-multiple-sparks` | playbook- prefix | unmapped | not read |
| `connect-three-sparks` | Spark | multi-node only | not read |
| `playbook-connect-three-sparks` | playbook- prefix | multi-node only | not read |
| `connect-to-your-spark` | Spark | P1/P2 — remote access reference | not read |
| `playbook-connect-to-your-spark` | playbook- prefix | P1/P2 — remote access reference | not read |
| `connect-two-sparks` | Spark | multi-node only | not read |
| `playbook-connect-two-sparks` | playbook- prefix | multi-node only | not read |
| `playbook-connect-two-stations` | playbook- prefix | unmapped | not read |
| `station-connect-two-stations` | Station | unmapped | not read |
| `cuda-x-data-science` | Spark | candidate analytics capability | not read |
| `playbook-cuda-x-data-science` | playbook- prefix | candidate analytics capability | not read |
| `playbook-cupynumeric` | playbook- prefix | unmapped | not read |
| `cutile-kernels` | Spark | unmapped | not read |
| `playbook-cutile-kernels` | playbook- prefix | unmapped | not read |
| `dgx-dashboard` | Spark | P4 — `get_system_status` reference | not read |
| `playbook-dgx-dashboard` | playbook- prefix | P4 — `get_system_status` reference | not read |
| `playbook-dgx-station-ai-skills` | playbook- prefix | unmapped | not read |
| `playbook-fine-tuning` | playbook- prefix | P7 candidate | not read |
| `flux-finetuning` | Spark | P7 candidate | not read |
| `playbook-flux-finetuning` | playbook- prefix | P7 candidate | not read |
| `playbook-gr00t` | playbook- prefix | unmapped | not read |
| `station-gr00t` | Station | unmapped | not read |
| `playbook-healthcare-agent` | playbook- prefix | unmapped | not read |
| `station-healthcare-agent` | Station | unmapped | not read |
| `hermes-agent` | Spark | P7 candidate (agent) | read 2026-12-22 (E5a, ADR-0025): own agent loop, gateway and scheduler; unpinned `curl \| sh` installers; default egress (Telegram, search, hosted models). **Not installed**; ideas reused (Deck Reviewer findings format, OpenClaw cron model) |
| `playbook-hermes-agent` | playbook- prefix | P7 candidate (agent) | not read |
| `playbook-hpc-sdk` | playbook- prefix | unmapped | not read |
| `isaac` | Spark | unmapped | not read |
| `playbook-isaac` | playbook- prefix | unmapped | not read |
| `jax` | Spark | unmapped | not read |
| `playbook-jax` | playbook- prefix | unmapped | not read |
| `playbook-kernel-dev-ft` | playbook- prefix | unmapped | not read |
| `station-kernel-dev-ft` | Station | unmapped | not read |
| `live-vlm-webui` | Spark | P5 — `analyze_image` reference; E4 live vision design (ADR-0024) | read 2026-12-22: WebRTC (aiortc) + every-Nth-frame sampling + skip while busy; base64 JPEG to an OpenAI-compatible endpoint (Ollama/vLLM); upstream NVIDIA-AI-IOT/live-vlm-webui Apache-2.0, ARM64 image 0.2.0; install unpinned (`curl \| sh`, `pipx`), own server, logs model answers: used as a reference, not installed |
| `playbook-live-vlm-webui` | playbook- prefix | P5 — `analyze_image` reference | not read |
| `playbook-living-home` | playbook- prefix | unmapped | not read |
| `llama-cpp` | Spark | candidate CPU/GPU inference backend | not read |
| `playbook-llama-cpp` | playbook- prefix | candidate CPU/GPU inference backend | not read |
| `llama-factory` | Spark | P7 candidate | not read |
| `playbook-llama-factory` | playbook- prefix | P7 candidate | not read |
| `playbook-llms` | playbook- prefix | unmapped | not read |
| `lm-studio` | Spark | desktop app; inventory only | not read |
| `playbook-lm-studio` | playbook- prefix | desktop app; inventory only | not read |
| `playbook-local-coding-agent` | playbook- prefix | P7 candidate | not read |
| `station-local-coding-agent` | Station | P7 candidate | not read |
| `playbook-mig` | playbook- prefix | unmapped | not read |
| `station-mig` | Station | unmapped | not read |
| `multi-agent-chatbot` | Spark | P6/P7 reference | not read |
| `playbook-multi-agent-chatbot` | playbook- prefix | P6/P7 reference | not read |
| `playbook-multi-gpu` | playbook- prefix | unmapped | not read |
| `multi-modal-inference` | Spark | P5 — local VLM reference | not read |
| `playbook-multi-modal-inference` | playbook- prefix | P5 — local VLM reference | not read |
| `multi-sparks-through-switch` | Spark | unmapped | not read |
| `playbook-multi-sparks-through-switch` | playbook- prefix | unmapped | not read |
| `playbook-nanochat` | playbook- prefix | unmapped | not read |
| `station-nanochat` | Station | unmapped | not read |
| `nccl` | Spark | multi-node only | not read |
| `playbook-nccl` | playbook- prefix | multi-node only | not read |
| `nemo-fine-tune` | Spark | P7 candidate | not read |
| `playbook-nemo-fine-tune` | playbook- prefix | P7 candidate | not read |
| `nemoclaw` | Spark | P7 candidate (agent) | read 2026-12-22 (E5a, ADR-0025): own agent loop, gateway and scheduler; unpinned `curl \| sh` installers; default egress (Telegram, search, hosted models). **Not installed**; ideas reused (Deck Reviewer findings format, OpenClaw cron model) |
| `playbook-nemoclaw` | playbook- prefix | P7 candidate (agent) | not read |
| `station-nemoclaw` | Station | P7 candidate (agent) | not read |
| `nemoclaw-applications` | Spark | unmapped | read 2026-12-22 (E5a, ADR-0025): own agent loop, gateway and scheduler; unpinned `curl \| sh` installers; default egress (Telegram, search, hosted models). **Not installed**; ideas reused (Deck Reviewer findings format, OpenClaw cron model) |
| `playbook-nemoclaw-applications` | playbook- prefix | unmapped | not read |
| `nemotron` | Spark | unmapped | not read |
| `playbook-nemotron` | playbook- prefix | unmapped | not read |
| `nim-llm` | Spark | candidate inference backend; NGC credentials needed | not read |
| `playbook-nim-llm` | playbook- prefix | candidate inference backend; NGC credentials needed | not read |
| `playbook-nvfp4-pretraining` | playbook- prefix | unmapped | not read |
| `station-nvfp4-pretraining` | Station | unmapped | not read |
| `nvfp4-quantization` | Spark | P7 — `quantize_model` | **read** (2026-12-21); **deferred, owner skipped** quantization in P7. Needs Qwen3.6 BF16 (~70 GB) and a gated calibration set |
| `playbook-nvfp4-quantization` | playbook- prefix | P7 — `quantize_model` | not read |
| `station-nvfp4-quantization` | Station | P7 — `quantize_model` | not read |
| `ollama` | Spark | P4 — `generate_text`, `generate_embeddings` (first inference adapter; D6) | not read |
| `open-webui` | Spark | inventory only (a chat UI; MCP-PEL is not a chat UI) | not read |
| `playbook-open-webui` | playbook- prefix | inventory only (a chat UI; MCP-PEL is not a chat UI) | not read |
| `openclaw` | Spark | P7 candidate (agent) | read 2026-12-22 (E5a, ADR-0025): own agent loop, gateway and scheduler; unpinned `curl \| sh` installers; default egress (Telegram, search, hosted models). **Not installed**; ideas reused (Deck Reviewer findings format, OpenClaw cron model) |
| `playbook-openclaw` | playbook- prefix | P7 candidate (agent) | not read |
| `openshell` | Spark | P7 — agent sandbox (`run_agent` → `compute`) | **read** (2026-12-21); adapted: pinned v0.1.12 binaries (not `curl \| sh`), loopback mTLS gateway, no OpenClaw or vLLM-on-0.0.0.0. **device-verified** (ADR-0017) |
| `playbook-openshell` | playbook- prefix | P7 — isolated agent worker (`submit_code_task`) | not read |
| `station-openshell` | Station | P7 — isolated agent worker (`submit_code_task`) | not read |
| `playbook-pair` | playbook- prefix | unmapped | not read |
| `playbook-portfolio-optimization` | playbook- prefix | unmapped | not read |
| `portfolio-optimization` | Spark | unmapped | not read |
| `playbook-pytorch-fine-tune` | playbook- prefix | P7 candidate | not read |
| `pytorch-fine-tune` | Spark | P7 candidate | not read |
| `playbook-rag-ai-workbench` | playbook- prefix | P5 — `search_documents` reference | not read |
| `rag-ai-workbench` | Spark | P5 — `search_documents` reference | not read |
| `reachy-photo-booth` | Spark | unmapped | not read |
| `station-rec-sys` | Station | unmapped | not read |
| `register-to-brev` | Spark | unmapped | not read |
| `playbook-sglang` | playbook- prefix | candidate inference backend (unscheduled) | not read |
| `sglang` | Spark | candidate inference backend (unscheduled) | not read |
| `playbook-sglang-inference` | playbook- prefix | candidate inference backend (unscheduled) | not read |
| `station-sglang-inference` | Station | candidate inference backend (unscheduled) | not read |
| `playbook-single-cell` | playbook- prefix | unmapped | not read |
| `single-cell` | Spark | unmapped | not read |
| `playbook-spark-reachy-photo-booth` | playbook- prefix | unmapped | not read |
| `spark-reachy-photo-booth` | Spark | unmapped | not read |
| `playbook-speculative-decoding` | playbook- prefix | P6 benchmark candidate | not read |
| `speculative-decoding` | Spark | P6 benchmark candidate | not read |
| `playbook-tailscale` | playbook- prefix | P2.8 — network path (D2). **Read 2026-12-20**: covers install and SSH access only; nothing on TLS for services | read |
| `tailscale` | Spark | P2.8 — network path (D2). **Read 2026-12-20**: covers install and SSH access only; nothing on TLS for services | read |
| `playbook-test` | playbook- prefix | unmapped | not read |
| `playbook-test-spark` | playbook- prefix | unmapped | not read |
| `playbook-test-station` | playbook- prefix | unmapped | not read |
| `playbook-token-server-woa-for-station` | playbook- prefix | unmapped | not read |
| `playbook-topic-modeling` | playbook- prefix | unmapped | not read |
| `station-topic-modeling` | Station | unmapped | not read |
| `playbook-trt-llm` | playbook- prefix | F2 — TensorRT-LLM | not read (the `trt-llm` README was used) |
| `trt-llm` | Spark | F2 — TensorRT-LLM (mandatory, Stage 2) | read 2026-12-24 (pinned commit and main identical, "Last Updated 04/28/2026"): image `nvcr.io/nvidia/tensorrt-llm/release:1.3.0rc13`, `trtllm-serve` on port 8355 (OpenAI-compatible), `free_gpu_memory_fraction` 0.8-0.9; facts in `APPLICATION_INTEGRATION_GUIDE.md` (TensorRT-LLM). **Built in F2** (ADR-0034): `adapters/manifests/trtllm-qwen3-8b.toml`, device-verified |
| `playbook-txt2kg` | playbook- prefix | P7 — `build_knowledge_graph` | not read |
| `station-txt2kg` | Station | P7 — `build_knowledge_graph` | not read |
| `txt2kg` | Spark | W3 — knowledge graph and GraphRAG (mandatory since 2026-12-24) | **read** (2026-12-21, re-read in more depth 2026-12-24: `APPLICATION_INTEGRATION_GUIDE.md`); the approach is reused, the stack is not (unpinned images, no database auth, its own Ollama and web UI) |
| `playbook-unsloth` | playbook- prefix | P7 — `submit_training_job` | not read |
| `unsloth` | Spark | P7 — `submit_training_job` | **read** (2026-12-21); **deferred, owner skipped** training in P7. Needs the NGC PyTorch image (~9.5 GB) and a base model |
| `playbook-vibe-coding` | playbook- prefix | unmapped | not read |
| `vibe-coding` | Spark | unmapped | not read |
| `playbook-video-gen-guide` | playbook- prefix | W3 — `generate_video` | **read** (2026-12-24): LTX-2.3 on Windows with RTX GPUs, not Spark |
| `playbook-video-producer` | playbook- prefix | unmapped | not read |
| `playbook-visual-gen-ai` | playbook- prefix | W3 video reference | **read** (2026-12-24): LTX-2 on Windows with RTX GPUs, not Spark |
| `playbook-vllm` | playbook- prefix | P4 — planner serving. **Read 2026-12-21** (Advanced path: settings, caches, health checks, troubleshooting, UMA note) | read |
| `station-vllm` | Station | P4 — `generate_text` (single device) | not read |
| `vllm` | Spark | P4 — `generate_text` (single device). **Read 2026-12-20** (Qwen3.6 section used for step A) | read |
| `playbook-vllm-cluster` | playbook- prefix | later — multi-node; needs a second Spark | not read |
| `playbook-vlm-finetuning` | playbook- prefix | P7 candidate | not read |
| `playbook-vscode` | playbook- prefix | inventory only | not read |
| `vscode` | Spark | inventory only | not read |
| `playbook-vss` | playbook- prefix | P5+ — video search and summarization | not read |
| `vss` | Spark | P5+ — video search and summarization | not read |
