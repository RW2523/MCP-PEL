#!/usr/bin/env bash
# Reviewed deployment profile: Qwen4-35B-A3B-FP8 on vLLM nightly, MCP-PEL's planning model.
#
# Sources (read 2026-12-20/21): https://recipes.vllm.ai/Qwen/Qwen4-35B-A3B
# (hardware=dgx_spark_gb10, variant=default (FP8), features=reasoning,text_only) and NVIDIA's
# playbooks nvidia/vllm and nvidia/playbook-vllm (dgx-spark-playbooks @ c2de3cef): health
# `/health`, models `/v1/models`, keep vLLM/FlashInfer/Triton caches between starts. Adapted:
#   - port on 127.0.0.1 only; no --privileged, no --ipc=host;
#   - P4.4 hardening (audit D1): runs as the project user, all capabilities dropped,
#     no-new-privileges, read-only root filesystem, process and memory caps, and a network with no
#     outbound route (the same as MCP-PEL's Ollama);
#   - weights at a pinned revision, read-only, offline; no HF_TOKEN; usage reporting off;
#   - --trust-remote-code IS required (custom tokenizer). The four Python files at this revision
#     were read before first use; start refuses unless they, and the config and tokenizer files,
#     match the reviewed SHA-256 lists;
#   - --language-model-only: the vision encoder needs driver R595+, this Spark runs R580;
#   - utilization 0.6, not the recipe's 0.75 (leaves memory for the rest of the Spark);
#   - 32K context and 4 sequences instead of --max-model-len auto (1M tokens).
set -euo pipefail

NAME=mcp-pel-vllm-qwen4
IMAGE=vllm/vllm-openai@sha256:edd92a635129b3a31b1594a7a29f607dd15dd2714e1b1af6061ccfdd2e4ff662
WEIGHTS="$HOME/.local/share/mcp-pel/models/Qwen4-35B-A3B-FP8"
CACHE="$HOME/.local/share/mcp-pel/vllm-cache"
SERVED=qwen4-35b-a3b-fp8
PORT=8000
NETWORK=mcp-pel-noegress
HERE="$(cd "$(dirname "$0")" && pwd)"
REVIEWED_CODE="$HERE/qwen4-35b-a3b-fp8.code.sha256"
REVIEWED_CONFIG="$HERE/qwen4-35b-a3b-fp8.config.sha256"

# No outbound route (masquerade off) and no outside DNS: each container's resolver is a dead
# address (--dns 127.0.0.1), so Docker's resolver answers container names but forwards nothing.
# Without it, names still resolved through the host and DNS could carry data out (P7 finding).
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
    (cd "$WEIGHTS" && sha256sum --check --quiet "$REVIEWED_CODE" "$REVIEWED_CONFIG") \
      || { echo "refusing: model code or configuration differs from the reviewed files" >&2; exit 1; }
    extra=$(cd "$WEIGHTS" && find . -name '*.py' -not -path './.cache/*' | sort | sed 's#^\./##')
    [ "$extra" = "$(awk '{print $2}' "$REVIEWED_CODE" | sort)" ] \
      || { echo "refusing: unreviewed Python files in the model directory" >&2; exit 1; }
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
      -e VLLM_USE_RUST_FRONTEND=1 \
      -e VLLM_ENGINE_READY_TIMEOUT_S=1800 \
      "$IMAGE" \
      "/models/$SERVED" \
      --served-model-name "$SERVED" \
      --host 0.0.0.0 --port 8000 \
      --trust-remote-code \
      --tensor-parallel-size 1 \
      --enable-prefix-caching \
      --disable-flashinfer-autotune \
      --kv-cache-dtype nvfp4 \
      --attention-config.indexer_kv_dtype fp8 \
      --reasoning-parser qwen4 \
      --language-model-only \
      --gpu-memory-utilization 0.6 \
      --max-model-len 32768 \
      --max-num-seqs 4 >/dev/null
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
