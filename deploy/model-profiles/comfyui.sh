#!/usr/bin/env bash
# Reviewed deployment profile: MCP-PEL's ComfyUI (P5.4, owner-approved 2026-12-21).
#
# Source (read 2026-12-21): NVIDIA playbook nvidia/comfy-ui (dgx-spark-playbooks @ c2de3cef):
# ComfyUI v0.28.2, DreamShaper 8, port 8188. Its venv install and `--listen 0.0.0.0` on the host
# are NOT used. Adapted:
#   - image built locally (deploy/comfyui/Dockerfile) on the pinned vLLM PyTorch; pinned by image id;
#   - published on 127.0.0.1:8188 only, on a network with no outbound route;
#   - project user, read-only root, all capabilities dropped, no-new-privileges, process and
#     memory caps; checkpoints mounted read-only (DreamShaper 8, sha256 879db523…);
#   - custom nodes, API (cloud) nodes and prompt metadata in images all disabled;
#   - input, output, temp and user folders on a private tmpfs that disappears when it stops;
#   - W3 (ADR-0038): the Wan 2.2 TI2V 5B files (diffusion model, VAE, text encoder; SHA-256 in
#     comfyui-models.lock.json) mounted read-only when present; the adapter checks each hash.
set -euo pipefail

NAME=mcp-pel-comfyui
IMAGE=sha256:243875b7603cda346e879cdd14b6a92f0c4fc6df443afd91956edbefa5f428b8
CHECKPOINTS="$HOME/.local/share/mcp-pel/comfyui/models/checkpoints"
MODELS="$HOME/.local/share/mcp-pel/comfyui/models"
NETWORK=mcp-pel-noegress
PORT=8188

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
    [ -f "$CHECKPOINTS/DreamShaper_8_pruned.safetensors" ] || { echo "checkpoint missing" >&2; exit 1; }
    ensure_network
    VIDEO=()
    for folder in diffusion_models vae text_encoders; do
      if [ -d "$MODELS/$folder" ]; then
        VIDEO+=(-v "$MODELS/$folder:/opt/comfyui/models/$folder:ro")
      fi
    done
    docker run -d --rm --name "$NAME" \
      --gpus all \
      --network "$NETWORK" \
      --dns 127.0.0.1 \
      -p "127.0.0.1:${PORT}:8188" \
      --user "$(id -u):$(id -g)" \
      --read-only \
      --tmpfs "/pel-comfy:rw,size=8g,uid=$(id -u),gid=$(id -g),mode=0700" \
      --tmpfs "/tmp:rw,size=4g,uid=$(id -u),gid=$(id -g),mode=0700" \
      --cap-drop ALL \
      --security-opt no-new-privileges:true \
      --pids-limit 1024 \
      --memory 32g \
      --cpus 8 \
      --shm-size 4g \
      -v "$CHECKPOINTS:/opt/comfyui/models/checkpoints:ro" \
      "${VIDEO[@]}" \
      -e HOME=/pel-comfy/home -e USER=pel -e LOGNAME=pel \
      -e XDG_CACHE_HOME=/pel-comfy/cache -e TRITON_CACHE_DIR=/pel-comfy/cache/triton \
      -e TORCHINDUCTOR_CACHE_DIR=/pel-comfy/cache/torchinductor \
      -e HF_HUB_OFFLINE=1 -e TRANSFORMERS_OFFLINE=1 -e DO_NOT_TRACK=1 \
      -e CUDA_LAUNCH_BLOCKING=1 `# nothing queued ahead, so a heat pause works at once (ADR-0053)` \
      --entrypoint sh \
      "$IMAGE" -c '
        mkdir -p /pel-comfy/home /pel-comfy/cache /pel-comfy/input /pel-comfy/output \
                 /pel-comfy/temp /pel-comfy/user &&
        exec python3 main.py --listen 0.0.0.0 --port 8188 \
          --disable-all-custom-nodes --disable-api-nodes --disable-metadata \
          --disable-auto-launch \
          --input-directory /pel-comfy/input --output-directory /pel-comfy/output \
          --temp-directory /pel-comfy/temp --user-directory /pel-comfy/user' >/dev/null
    echo "started $NAME on 127.0.0.1:${PORT}"
    ;;
  pause)  # heat pacing (ADR-0053): our own container only; its GPU work ends within a step
    docker pause "$NAME" >/dev/null
    ;;
  resume)
    docker unpause "$NAME" >/dev/null
    ;;
  stop)
    docker unpause "$NAME" >/dev/null 2>&1 || true  # a paused program cannot end by itself
    docker stop "$NAME" >/dev/null 2>&1 || true
    echo "stopped $NAME"
    ;;
  status)
    docker ps --filter "name=^${NAME}$" --format '{{.Names}} {{.Status}} {{.Ports}}'
    ;;
  *)
    echo "usage: $0 start|pause|resume|stop|status" >&2; exit 2 ;;
esac
