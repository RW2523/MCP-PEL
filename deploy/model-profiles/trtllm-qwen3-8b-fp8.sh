#!/usr/bin/env bash
# Reviewed deployment profile: nvidia/Qwen3-8B-FP8 on TensorRT-LLM 1.3.0rc13 (F2, ADR-0034).
#
# Source (read 2026-12-24): NVIDIA's nvidia/trt-llm playbook (dgx-spark-playbooks @ c2de3cef):
# image nvcr.io/nvidia/tensorrt-llm/release:1.3.0rc13, `trtllm-serve <model> --max_batch_size 64
# --port 8355 --extra_llm_api_options <yaml>`. Adapted the same way as MCP-PEL's vLLM profiles:
#   - image pinned by its arm64 digest; port on 127.0.0.1 only; no --network host, no --ipc host;
#   - runs as the project user, all capabilities dropped, no-new-privileges, read-only root
#     filesystem, process and memory caps, and a network with no outbound route or outside DNS;
#   - weights at a pinned revision (2cebc4c89e25), read-only, offline, no HF_TOKEN; the model
#     ships no code (no --trust_remote_code) and start refuses unless every file matches the
#     reviewed SHA-256 list and no Python file is present;
#   - usage telemetry off four ways (--no-telemetry, TRTLLM_NO_USAGE_STATS, TELEMETRY_DISABLED,
#     DO_NOT_TRACK), on top of the missing route;
#   - 8 sequences and a 16K context instead of 64 and the model's 40K; KV cache capped at 64K
#     tokens; thinking always off (no reasoning parser; see the .yml file).
set -euo pipefail

NAME=mcp-pel-trtllm-qwen3-8b
IMAGE=nvcr.io/nvidia/tensorrt-llm/release@sha256:4f30c464ead64fb9727a24064b25057dacc07bef848022421108e544c91f0965
WEIGHTS="$HOME/.local/share/mcp-pel/models/Qwen3-8B-FP8"
CACHE="$HOME/.local/share/mcp-pel/trtllm-cache"
SERVED=qwen3-8b-fp8
PORT=8355
NETWORK=mcp-pel-noegress
HERE="$(cd "$(dirname "$0")" && pwd)"
REVIEWED_CONFIG="$HERE/trtllm-qwen3-8b-fp8.config.sha256"
OPTIONS="$HERE/trtllm-qwen3-8b-fp8.yml"

# No outbound route (masquerade off) and no outside DNS: each container's resolver is a dead
# address (--dns 127.0.0.1), so Docker's resolver answers container names but forwards nothing.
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
      || { echo "refusing: model files differ from the reviewed files" >&2; exit 1; }
    extra=$(cd "$WEIGHTS" && find . -name '*.py' -not -path './.cache/*' | head -1)
    [ -z "$extra" ] || { echo "refusing: Python files in the model directory" >&2; exit 1; }
    mkdir -p "$CACHE" && chmod 700 "$CACHE"
    ensure_network
    docker run -d --rm --name "$NAME" \
      --gpus all \
      --network "$NETWORK" \
      --dns 127.0.0.1 \
      -p "127.0.0.1:${PORT}:8355" \
      --user "$(id -u):$(id -g)" \
      --read-only \
      --tmpfs /tmp:rw,size=8g \
      --cap-drop ALL \
      --security-opt no-new-privileges:true \
      --pids-limit 4096 \
      --memory 48g \
      --cpus 12 \
      --shm-size 16g \
      --ulimit memlock=-1 --ulimit stack=67108864 \
      -v "$WEIGHTS:/models/$SERVED:ro" \
      -v "$OPTIONS:/pel-config/options.yml:ro" \
      -v "$CACHE:/pel-cache:rw" \
      -e HOME=/pel-cache -e USER=pel -e LOGNAME=pel \
      -e XDG_CACHE_HOME=/pel-cache \
      -e TRITON_CACHE_DIR=/pel-cache/triton \
      -e TORCHINDUCTOR_CACHE_DIR=/pel-cache/torchinductor \
      -e FLASHINFER_WORKSPACE_BASE=/pel-cache \
      -e HF_HOME=/pel-cache/huggingface \
      -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 \
      -e TRTLLM_NO_USAGE_STATS=1 -e TELEMETRY_DISABLED=1 -e DO_NOT_TRACK=1 \
      "$IMAGE" \
      trtllm-serve serve "/models/$SERVED" \
      --served_model_name "$SERVED" \
      --host 0.0.0.0 --port 8355 \
      --backend pytorch \
      --max_batch_size 8 \
      --max_seq_len 16384 \
      --max_num_tokens 8192 \
      --no-telemetry \
      --config /pel-config/options.yml >/dev/null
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
