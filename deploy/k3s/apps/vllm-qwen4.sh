#!/usr/bin/env bash
# Reviewed orchestrated-mode profile for MCP-PEL's planner, Qwen4-35B-A3B-FP8 on vLLM (E6,
# ADR-0028). Same interface, port and pre-start checks as the Docker profile
# deploy/model-profiles/qwen4-35b-a3b-fp8.sh: the weights' code and configuration must match the
# reviewed hashes, and no unreviewed Python file may sit in the model directory.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
PROFILES="$HERE/../../model-profiles"
APP=vllm-qwen4
MANIFEST="$HERE/vllm-qwen4.yaml"
PORT=8000
WEIGHTS="$HOME/.local/share/mcp-pel/models/Qwen4-35B-A3B-FP8"
REVIEWED_CODE="$PROFILES/qwen4-35b-a3b-fp8.code.sha256"
REVIEWED_CONFIG="$PROFILES/qwen4-35b-a3b-fp8.config.sha256"
# shellcheck source=deploy/k3s/apps/common.sh
. "$HERE/common.sh"
if [ "${1:-}" = start ]; then
  [ -f "$WEIGHTS/config.json" ] || { echo "weights not found in $WEIGHTS" >&2; exit 1; }
  (cd "$WEIGHTS" && sha256sum --check --quiet "$REVIEWED_CODE" "$REVIEWED_CONFIG") \
    || { echo "refusing: model code or configuration differs from the reviewed files" >&2; exit 1; }
  extra=$(cd "$WEIGHTS" && find . -name '*.py' -not -path './.cache/*' | sort | sed 's#^\./##')
  [ "$extra" = "$(awk '{print $2}' "$REVIEWED_CODE" | sort)" ] \
    || { echo "refusing: unreviewed Python files in the model directory" >&2; exit 1; }
fi
k3s_profile "$@"
