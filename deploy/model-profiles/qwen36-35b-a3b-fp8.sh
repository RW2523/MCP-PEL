#!/usr/bin/env bash
# Reviewed deployment profile: Qwen3.6-35B-A3B-FP8 on vLLM, for PEL-Bench (model test step A).
#
# Sources (read 2026-12-20): NVIDIA playbook nvidia/vllm, section "Run Agent Ready Qwen3.6 35B"
# (dgx-spark-playbooks @ c2de3cef), and https://recipes.vllm.ai/Qwen/Qwen3.6-35B-A3B
# (hardware=dgx_spark_gb10, variant=fp8). Adapted, not copied:
#   - port published on 127.0.0.1 only (playbook: all interfaces);
#   - no --privileged, no --ipc=host (a private /dev/shm instead), no-new-privileges;
#   - weights from a project-owned directory, mounted read-only, pinned revision; offline;
#   - no HF_TOKEN (the model is not gated); vLLM usage reporting disabled;
#   - no --trust-remote-code (vLLM implements this architecture; the repo ships no code);
#   - utilization 0.5, the recipe's cap for GB10's unified memory; 32K context, 4 sequences.
# Image: the vllm/vllm-openai:cu130-nightly already on this Spark (vLLM 0.19.2rc1, CUDA 13.0),
# pinned by digest. The recipe needs vLLM >= 0.17.0.
set -euo pipefail

NAME=mcp-pel-vllm-qwen36
IMAGE=vllm/vllm-openai@sha256:3dbe092ec5b2cef63b6104d33fa75d6ce53a7870962529ada69f78bbbc38e776
WEIGHTS="$HOME/.local/share/mcp-pel/models/Qwen3.6-35B-A3B-FP8"
SERVED=qwen3.6-35b-a3b-fp8
PORT=8000

case "${1:-}" in
  start)
    [ -f "$WEIGHTS/config.json" ] || { echo "weights not found in $WEIGHTS" >&2; exit 1; }
    docker run -d --rm --name "$NAME" \
      --gpus all \
      --security-opt no-new-privileges:true \
      --shm-size 16g \
      -p "127.0.0.1:${PORT}:8000" \
      -v "$WEIGHTS:/models/$SERVED:ro" \
      -v mcp-pel-vllm-cache:/root/.cache \
      -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
      -e VLLM_NO_USAGE_STATS=1 -e DO_NOT_TRACK=1 \
      "$IMAGE" \
      "/models/$SERVED" \
      --served-model-name "$SERVED" \
      --host 0.0.0.0 --port 8000 \
      --tensor-parallel-size 1 \
      --reasoning-parser qwen3 \
      --language-model-only \
      --gpu-memory-utilization 0.5 \
      --max-model-len 32768 \
      --max-num-seqs 4 \
      --enable-prefix-caching
    ;;
  stop)
    docker stop "$NAME"
    ;;
  status)
    docker ps --filter "name=^${NAME}$" --format '{{.Names}} {{.Status}} {{.Ports}}'
    ;;
  *)
    echo "usage: $0 start|stop|status" >&2; exit 2 ;;
esac
