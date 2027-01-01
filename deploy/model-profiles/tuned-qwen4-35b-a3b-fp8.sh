#!/usr/bin/env bash
# Reviewed deployment profile: the same planner as qwen4-35b-a3b-fp8.sh (the validated
# configuration, unchanged) with named, optional speed settings (ADR-0059):
#
#   tuned-qwen4-35b-a3b-fp8.sh start SWITCH [SWITCH ...] | stop | status
#
# Same image, weights, reviewed hashes, hardening, network, memory limits and container name, so
# only one of the two can run. A switch is a name from the closed list below, never an argument:
#   moe_triton | moe_marlin            one kernel for the expert layers
#   trunk_fp8_channel | trunk_fp8_block   the dense layers quantized to FP8 while loading
#   kv_fp8                             FP8 instead of NVFP4 for the key/value cache
#   engram_disk                        N-gram table read from the weight files, not kept in memory
#   mtp                                drafts from the model's own extra layer, 2 tokens
#   dflash2                            drafts from a small separate model, 3 tokens
#
# Adapted from https://github.com/prestonlogan/Qwen4-35B-FP8-Single-DGX-Spark @ 9c486124 (MIT),
# read and never run. Not taken from it: its patch of vLLM's source files, host networking, root,
# 0.0.0.0, --ipc host, downloads at start and free-form arguments (ADR-0059).
# The draft model (RadixArk/Qwen4-35B-A3B-Dflash2, Apache-2.0, revision 162f0a55) is optional;
# dflash2 refuses to start unless its files match their reviewed SHA-256.
set -euo pipefail

NAME=mcp-pel-vllm-qwen4
IMAGE=vllm/vllm-openai@sha256:edd92a635129b3a31b1594a7a29f607dd15dd2714e1b1af6061ccfdd2e4ff662
WEIGHTS="$HOME/.local/share/mcp-pel/models/Qwen4-35B-A3B-FP8"
CACHE="$HOME/.local/share/mcp-pel/vllm-cache"
SERVED=qwen4-35b-a3b-fp8
PORT=8000
NETWORK=mcp-pel-noegress
HERE="$(cd "$(dirname "$0")" && pwd)"
DRAFT="$HOME/.local/share/mcp-pel/models/Qwen4-35B-A3B-Dflash2"
REVIEWED_DRAFT="$HERE/tuned-qwen4-35b-a3b-fp8.draft.sha256"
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

# One optimization per group. Sets EXTRA (vLLM arguments), MOUNTS, KV and VARIANT.
KV=nvfp4
VARIANT=""
EXTRA=()
MOUNTS=()
GROUPS_SEEN=" "
TRUNK_FP8='{"targets":{"re:.*\\.linear_attn\\.(in_proj_qkvz|out_proj)$":"KIND","re:.*\\.mlp\\.shared_expert\\.(gate_up_proj|down_proj)$":"KIND","re:.*\\.self_attn\\.(qkv_proj|o_proj)$":"KIND"}}'

use_switch() {
  local group
  case "$1" in
    moe_triton) group=moe; EXTRA+=(--moe-backend triton) ;;
    moe_marlin) group=moe; EXTRA+=(--moe-backend marlin) ;;
    trunk_fp8_channel) group=trunk; EXTRA+=(--quantization-config "${TRUNK_FP8//KIND/fp8_per_channel}") ;;
    trunk_fp8_block) group=trunk; EXTRA+=(--quantization-config "${TRUNK_FP8//KIND/fp8_per_block}") ;;
    kv_fp8) group=kv; KV=fp8 ;;
    engram_disk) group=engram; EXTRA+=(--engram-config '{"disk_offload":true}') ;;
    mtp) group=draft; EXTRA+=(--speculative-config '{"method":"mtp","num_speculative_tokens":2}') ;;
    dflash2)
      group=draft
      (cd "$DRAFT" 2>/dev/null && sha256sum --check --quiet "$REVIEWED_DRAFT") \
        || { echo "refusing: the draft model is missing or differs from the reviewed files" >&2; exit 1; }
      [ -z "$(find "$DRAFT" -name '*.py')" ] \
        || { echo "refusing: unreviewed Python files in the draft model directory" >&2; exit 1; }
      MOUNTS+=(-v "$DRAFT:/models/draft:ro")
      EXTRA+=(--hf-overrides '{"aux_hidden_state":"hc_mix"}' --speculative-config
        '{"method":"dflash","model":"/models/draft","num_speculative_tokens":3,"draft_sample_method":"probabilistic","rejection_sample_method":"block","kv_cache_dtype":"fp8"}') ;;
    *) echo "refusing: unknown switch" >&2; exit 2 ;;
  esac
  case "$GROUPS_SEEN" in
    *" $group "*) echo "refusing: two switches change the same thing ($group)" >&2; exit 2 ;;
  esac
  GROUPS_SEEN="$GROUPS_SEEN$group "
  VARIANT="${VARIANT:+$VARIANT.}$1"
}

case "${1:-}" in
  start)
    shift
    [ "$#" -gt 0 ] || { echo "refusing: no switch named; use qwen4-35b-a3b-fp8.sh" >&2; exit 2; }
    for switch in "$@"; do use_switch "$switch"; done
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
      -v "$WEIGHTS:/models/$VARIANT/$SERVED:ro" \
      ${MOUNTS[@]+"${MOUNTS[@]}"} \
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
      "/models/$VARIANT/$SERVED" \
      --served-model-name "$SERVED" \
      --host 0.0.0.0 --port 8000 \
      --trust-remote-code \
      --tensor-parallel-size 1 \
      --enable-prefix-caching \
      --disable-flashinfer-autotune \
      --kv-cache-dtype "$KV" \
      --attention-config.indexer_kv_dtype fp8 \
      --reasoning-parser qwen4 \
      --language-model-only \
      --gpu-memory-utilization 0.6 \
      --max-model-len 32768 \
      --max-num-seqs 4 \
      ${EXTRA[@]+"${EXTRA[@]}"} >/dev/null
    echo "started $NAME ($VARIANT) on 127.0.0.1:${PORT}"
    ;;
  stop)
    docker stop "$NAME" >/dev/null 2>&1 || true
    echo "stopped $NAME"
    ;;
  status)
    docker ps --filter "name=^${NAME}$" --format '{{.Names}} {{.Status}} {{.Ports}}'
    ;;
  *)
    echo "usage: $0 start SWITCH...|stop|status" >&2; exit 2 ;;
esac
