#!/usr/bin/env bash
# Reviewed orchestrated-mode profile for MCP-PEL's ComfyUI (E6, ADR-0028). Same interface, port
# and pre-start check as deploy/model-profiles/comfyui.sh; the adapter still verifies the
# checkpoint's SHA-256 and runs only the reviewed workflow template.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
APP=comfyui
MANIFEST="$HERE/comfyui.yaml"
PORT=8188
# shellcheck source=deploy/k3s/apps/common.sh
. "$HERE/common.sh"
if [ "${1:-}" = start ]; then
  [ -f "$HOME/.local/share/mcp-pel/comfyui/models/checkpoints/DreamShaper_8_pruned.safetensors" ] \
    || { echo "checkpoint missing" >&2; exit 1; }
fi
k3s_profile "$@"
