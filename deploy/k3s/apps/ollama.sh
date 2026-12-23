#!/usr/bin/env bash
# Reviewed orchestrated-mode profile for MCP-PEL's own Ollama (E6, ADR-0028). Same interface
# as deploy/model-profiles/ollama.sh (start | stop | status) and the same 127.0.0.1 port, so the
# Ollama adapter, the lifecycle manager and their tests are the same in both modes.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
APP=ollama
MANIFEST="$HERE/ollama.yaml"
PORT=11435
# shellcheck source=deploy/k3s/apps/common.sh
. "$HERE/common.sh"
if [ "${1:-}" = start ]; then
  [ -d "$HOME/.local/share/mcp-pel/ollama/models/manifests" ] \
    || { echo "model store not found" >&2; exit 1; }
fi
k3s_profile "$@"
