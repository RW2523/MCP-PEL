#!/usr/bin/env bash
# MEASUREMENT ONLY (F2, ADR-0034): vLLM serving the same nvidia/Qwen3-8B-FP8 files as the
# TensorRT-LLM profile, so the two engines are compared on one model, precision, prompt set and
# context. Never registered with the gateway; run only by tools/measure_backends.py --reference.
#
# The hardening of MCP-PEL's vLLM profiles (qwen36-35b-a3b-fp8.sh, same pinned image): project
# user, no capabilities, read-only root, caps, no outbound route or outside DNS, loopback port,
# offline weights checked against the reviewed list, no Python files. Like the TensorRT-LLM
# profile: no reasoning parser, thinking off per request, 16K context, 8 sequences; utilization
# 0.25 of the unified memory (about 30 GiB).
set -euo pipefail

NAME=mcp-pel-vllm-ref-qwen3-8b
IMAGE=vllm/vllm-openai@sha256:edd92a635129b3a31b1594a7a29f607dd15dd2714e1b1af6061ccfdd2e4ff662
WEIGHTS="$HOME/.local/share/mcp-pel/models/Qwen3-8B-FP8"
CACHE="$HOME/.local/share/mcp-pel/vllm-cache"
SERVED=qwen3-8b-fp8
PORT=8357
NETWORK=mcp-pel-noegress
HERE="$(cd "$(dirname "$0")" && pwd)"
REVIEWED_CONFIG="$HERE/trtllm-qwen3-8b-fp8.config.sha256"

# No outbound route (masquerade off) and no outside DNS (see the other profiles).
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
      --memory 48g \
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
      --gpu-memory-utilization 0.25 \
      --max-model-len 16384 \
      --max-num-seqs 8 \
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
