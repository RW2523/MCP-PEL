#!/usr/bin/env bash
# Reviewed deployment profile: Qwen3.6-35B-A3B-FP8 on vLLM, the fallback planning model and the
# PEL-Bench comparison baseline (model test step A).
#
# Sources (read 2026-12-20): NVIDIA playbook nvidia/vllm, section "Run Agent Ready Qwen3.6 35B"
# (dgx-spark-playbooks @ c2de3cef), and https://recipes.vllm.ai/Qwen/Qwen3.6-35B-A3B
# (hardware=dgx_spark_gb10, variant=fp8). Adapted, not copied:
#   - port published on 127.0.0.1 only (playbook: all interfaces);
#   - stabilization fix R03 (2026-12-21): the same hardening as the Qwen4 profile. Runs as the
#     project user, all capabilities dropped, no-new-privileges, read-only root filesystem,
#     process and memory caps, a network with no outbound route and a dead DNS resolver. Before
#     this fix the profile ran as root with a writable root filesystem and internet access;
#   - weights from a project-owned directory, mounted read-only, revision c653bba4, offline;
#     start refuses unless the configuration and tokenizer files match the SHA-256 list beside
#     this script (checked on 2026-12-21 against the download records of that revision) and the
#     model directory holds no Python files (this repository ships none);
#   - no HF_TOKEN (the model is not gated); vLLM usage reporting disabled;
#   - no --trust-remote-code (vLLM implements this architecture);
#   - utilization 0.5, the recipe's cap for GB10's unified memory; 32K context, 4 sequences.
# Image: the vllm/vllm-openai:cu130-nightly already on this Spark (vLLM 0.19.2rc1, CUDA 13.0),
# pinned by digest. The recipe needs vLLM >= 0.17.0.
set -euo pipefail

NAME=mcp-pel-vllm-qwen36
IMAGE=vllm/vllm-openai@sha256:3dbe092ec5b2cef63b6104d33fa75d6ce53a7870962529ada69f78bbbc38e776
WEIGHTS="$HOME/.local/share/mcp-pel/models/Qwen3.6-35B-A3B-FP8"
CACHE="$HOME/.local/share/mcp-pel/vllm-cache-qwen36"
SERVED=qwen3.6-35b-a3b-fp8
PORT=8000
NETWORK=mcp-pel-noegress
HERE="$(cd "$(dirname "$0")" && pwd)"
REVIEWED_CONFIG="$HERE/qwen36-35b-a3b-fp8.config.sha256"

# No outbound route (masquerade off) and no outside DNS (--dns 127.0.0.1), as for every other
# MCP-PEL model container.
ensure_network() {
  if ! docker network inspect "$NETWORK" >/dev/null 2>&1; then
    docker network create --driver bridge \
      --opt com.docker.network.bridge.enable_ip_masquerade=false \
      --label org.mcp-pel=network "$NETWORK" >/dev/null
  fi
}

case "${1:-}" in
  start)
    [ -f "$WEIGHTS/config.json" ] || { echo "weights not found in $WEIGHTS" >&2; exit 1; }
    (cd "$WEIGHTS" && sha256sum --check --quiet "$REVIEWED_CONFIG") \
      || { echo "refusing: model configuration differs from the reviewed files" >&2; exit 1; }
    extra=$(cd "$WEIGHTS" && find . -name '*.py' -not -path './.cache/*' | head -1)
    [ -z "$extra" ] || { echo "refusing: Python files in the model directory" >&2; exit 1; }
    mkdir -p "$CACHE" && chmod 700 "$CACHE"
    ensure_network
    docker run -d --rm --name "$NAME" \
      --gpus all \
      --network "$NETWORK" \
      --dns 127.0.0.1 \
      -p "127.0.0.1:${PORT}:8000" \
      --user "$(id -u):$(id -g)" \
      --read-only \
      --tmpfs /tmp:rw,size=8g \
      --cap-drop ALL \
      --security-opt no-new-privileges:true \
      --pids-limit 4096 \
      --memory 100g \
      --cpus 12 \
      --shm-size 16g \
      -v "$WEIGHTS:/models/$SERVED:ro" \
      -v "$CACHE:/pel-cache:rw" \
      -e HOME=/pel-cache -e USER=pel -e LOGNAME=pel \
      -e XDG_CACHE_HOME=/pel-cache \
      -e VLLM_CACHE_ROOT=/pel-cache/vllm \
      -e TRITON_CACHE_DIR=/pel-cache/triton \
      -e TORCHINDUCTOR_CACHE_DIR=/pel-cache/torchinductor \
      -e HF_HOME=/pel-cache/huggingface \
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
      --enable-prefix-caching >/dev/null
    echo "started $NAME on 127.0.0.1:${PORT}"
    ;;
  stop)
    docker stop "$NAME" >/dev/null 2>&1 || true
    echo "stopped $NAME"
    ;;
  status)
    docker ps --filter "name=^${NAME}$" --format '{{.Names}} {{.Status}} {{.Ports}}'
    ;;
  *)
    echo "usage: $0 start|stop|status" >&2; exit 2 ;;
esac
