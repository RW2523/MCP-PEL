#!/usr/bin/env bash
# Reviewed deployment profile: MCP-PEL's own Ollama (P4, decision D6 option A).
#
# Sources (read 2026-12-20): NVIDIA playbook nvidia/ollama (dgx-spark-playbooks @ c2de3cef):
# API on port 11434, /api/chat, /api/tags. Its install script (curl | sh) is NOT used; the
# official image is pinned by digest instead. Adapted for MCP-PEL:
#   - published on 127.0.0.1:11435 only (the installed Ollama's default 11434 is left alone);
#   - models: MCP-PEL's own copy (tools/ollama_import.py), mounted read-only, digests in
#     deploy/model-profiles/ollama-models.lock.json;
#   - no internet: a bridge network with outbound NAT disabled, so pulls cannot work even if
#     requested (and the read-only store would refuse them anyway);
#   - a loaded model stays loaded until the container stops (KEEP_ALIVE=-1): the gateway alone decides
#     how long that is (idle time, memory, operator; ADR-0061);
#   - read-only root filesystem, all capabilities dropped, no-new-privileges, memory and process
#     caps (the cgroup limits ADR-0010 lists as missing for plain executors).
set -euo pipefail

NAME=mcp-pel-ollama
IMAGE=ollama/ollama@sha256:d77166071334b4e4f1047054cbf9492e444b2d34dcd4b4dea571ef3aeeed896d
MODELS="$HOME/.local/share/mcp-pel/ollama/models"
NETWORK=mcp-pel-noegress
PORT=11435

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
    [ -d "$MODELS/manifests" ] || { echo "model store not found: $MODELS" >&2; exit 1; }
    ensure_network
    docker run -d --rm --name "$NAME" \
      --gpus all \
      --network "$NETWORK" \
      --dns 127.0.0.1 \
      -p "127.0.0.1:${PORT}:11434" \
      --read-only \
      --user "$(id -u):$(id -g)" \
      --tmpfs "/home/ollama:rw,size=64m,mode=0700,uid=$(id -u),gid=$(id -g)" \
      --tmpfs /tmp:rw,size=1g \
      -e HOME=/home/ollama \
      --cap-drop ALL \
      --security-opt no-new-privileges:true \
      --pids-limit 512 \
      --memory 80g \
      --cpus 8 \
      -v "$MODELS:/models:ro" \
      -e OLLAMA_MODELS=/models \
      -e OLLAMA_HOST=0.0.0.0:11434 \
      -e OLLAMA_NOPRUNE=1 \
      -e OLLAMA_KEEP_ALIVE=-1 \
      -e OLLAMA_MAX_LOADED_MODELS=2 \
      -e OLLAMA_NUM_PARALLEL=2 \
      "$IMAGE" >/dev/null
    echo "started $NAME on 127.0.0.1:${PORT}"
    ;;
  migrate)
    # One-time: Ollama 0.40 converts the store to its manifests-v2 layout on first read. Only
    # MCP-PEL's own copy is ever mounted writable, and only for this step; normal starts are
    # read-only.
    [ -d "$MODELS/manifests" ] || { echo "model store not found: $MODELS" >&2; exit 1; }
    ensure_network
    docker run -d --rm --name "${NAME}-migrate" \
      --network "$NETWORK" --dns 127.0.0.1 -p "127.0.0.1:${PORT}:11434" \
      --read-only --user "$(id -u):$(id -g)" \
      --tmpfs "/home/ollama:rw,size=64m,mode=0700,uid=$(id -u),gid=$(id -g)" \
      --tmpfs /tmp:rw,size=1g -e HOME=/home/ollama \
      --cap-drop ALL --security-opt no-new-privileges:true --pids-limit 256 --memory 4g \
      -v "$MODELS:/models:rw" -e OLLAMA_MODELS=/models -e OLLAMA_HOST=0.0.0.0:11434 \
      -e OLLAMA_NOPRUNE=1 "$IMAGE" >/dev/null
    for _ in $(seq 1 60); do
      curl -sf "http://127.0.0.1:${PORT}/api/tags" >/dev/null 2>&1 && break
      sleep 1
    done
    curl -s "http://127.0.0.1:${PORT}/api/tags"
    echo
    docker stop "${NAME}-migrate" >/dev/null
    ;;
  stop)
    docker stop "$NAME" >/dev/null 2>&1 || true
    echo "stopped $NAME"
    ;;
  status)
    docker ps --filter "name=^${NAME}$" --format '{{.Names}} {{.Status}} {{.Ports}}'
    ;;
  *)
    echo "usage: $0 start|stop|status" >&2
    exit 2
    ;;
esac
