#!/usr/bin/env bash
# Reviewed deployment profile: Qwen4-35B-A3B-FP8 on vLLM nightly, for PEL-Bench (model test step B).
#
# Source (read 2026-12-20): https://recipes.vllm.ai/Qwen/Qwen4-35B-A3B
# (hardware=dgx_spark_gb10, variant=default (FP8), features=reasoning,text_only). Adapted:
#   - port on 127.0.0.1 only; no --privileged, no --ipc=host; no-new-privileges;
#   - weights at a pinned revision, read-only, offline; no HF_TOKEN; usage reporting off;
#   - --trust-remote-code IS required (custom tokenizer). The four Python files at this revision
#     were read before first use; start refuses unless their SHA-256 match the reviewed list;
#   - --language-model-only: the vision encoder needs driver R595+, this Spark runs R580;
#   - utilization 0.6, not the recipe's 0.75: with the 20.5 GB N-gram table in host memory, 0.75
#     would leave about 6 GiB of this Spark's unified memory for everything else;
#   - 32K context and 4 sequences instead of --max-model-len auto (1M tokens).
set -euo pipefail

NAME=mcp-pel-vllm-qwen4
IMAGE=vllm/vllm-openai@sha256:edd92a635129b3a31b1594a7a29f607dd15dd2714e1b1af6061ccfdd2e4ff662
WEIGHTS="$HOME/.local/share/mcp-pel/models/Qwen4-35B-A3B-FP8"
SERVED=qwen4-35b-a3b-fp8
PORT=8000
REVIEWED_CODE="$(cd "$(dirname "$0")" && pwd)/qwen4-35b-a3b-fp8.code.sha256"

case "${1:-}" in
  start)
    [ -f "$WEIGHTS/config.json" ] || { echo "weights not found in $WEIGHTS" >&2; exit 1; }
    (cd "$WEIGHTS" && sha256sum --check --quiet "$REVIEWED_CODE") \
      || { echo "refusing: model code differs from the reviewed files" >&2; exit 1; }
    extra=$(cd "$WEIGHTS" && find . -name '*.py' -not -path './.cache/*' | sort | sed 's#^\./##')
    [ "$extra" = "$(awk '{print $2}' "$REVIEWED_CODE" | sort)" ] \
      || { echo "refusing: unreviewed Python files in the model directory" >&2; exit 1; }
    docker run -d --rm --name "$NAME" \
      --gpus all \
      --security-opt no-new-privileges:true \
      --shm-size 16g \
      -p "127.0.0.1:${PORT}:8000" \
      -v "$WEIGHTS:/models/$SERVED:ro" \
      -v mcp-pel-vllm-cache:/root/.cache \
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
      --max-num-seqs 4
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
