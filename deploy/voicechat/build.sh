#!/usr/bin/env bash
# Build the image of the VoiceChat experiment (ADR-0062) from its reviewed, pinned sources.
#
# Source: pipecat-ai/nemotron-voicechat-dgx-spark @ 587c3e08 (both Dockerfiles and the scripts they
# run were read 2027-01-01). Their launcher and their build script are not used. Different here:
#   - the build uses Docker's ordinary network, not the host's (--network host);
#   - few compile jobs, each on the cooler processors and waiting while the Spark is warm
#     (cool/cool-compile, added to the base image; their sources stay unchanged);
#   - their own hashing code runs in a container without a network, not on the host.
# Needs the internet, and the owner's OK (given 2027-01-01). Starts nothing.
set -euo pipefail

COMMIT=587c3e08df6da1b99454aa11afd28392e9c5a5e8
VLLM=b31e9326a7d9394aab8c767f8ebe225c65594b60
BASE=nvcr.io/nvidia/pytorch:25.12-py3@sha256:1dc787f5c6264fcc1c99809f99b84823e73ed4588d5a581b94290fc2a8fecff8
COOL=mcp-pel.local/voicechat-base:25.12
NATIVE=mcp-pel.local/voicechat-vllm:b31e9326
IMAGE=mcp-pel.local/voicechat:587c3e08
WORK="$HOME/.local/share/mcp-pel/build/voicechat"
JOBS="${JOBS:-4}"

# A clone at an exact commit, without hooks.
source_at() {
  local url=$1 commit=$2 target=$3
  [ -d "$target/.git" ] || git -c core.hooksPath=/dev/null clone -q --filter=blob:none --no-checkout "$url" "$target"
  git -C "$target" -c core.hooksPath=/dev/null checkout -q --detach "$commit"
  [ "$(git -C "$target" rev-parse HEAD)" = "$commit" ] || { echo "wrong commit in $target" >&2; exit 1; }
  [ -z "$(git -C "$target" status --porcelain)" ] || { echo "changed files in $target" >&2; exit 1; }
}

mkdir -p "$WORK" && chmod 700 "$WORK"
source_at https://github.com/pipecat-ai/nemotron-voicechat-dgx-spark.git "$COMMIT" "$WORK/src"
source_at https://github.com/vllm-project/vllm.git "$VLLM" "$WORK/vllm"

docker image inspect "$BASE" >/dev/null 2>&1 || docker pull --quiet --platform linux/arm64 "$BASE"

export DOCKER_BUILDKIT=1
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
docker build --platform linux/arm64 --progress plain --build-arg "BASE=$BASE" \
  --label org.mcp-pel=voicechat-build --tag "$COOL" "$HERE/cool"
docker build --platform linux/arm64 --progress plain \
  --build-arg "BASE_IMAGE=$COOL" --build-arg "MAX_JOBS=$JOBS" --build-arg NVCC_THREADS=1 \
  --label org.mcp-pel=voicechat-build \
  --file "$WORK/src/container/Dockerfile.public-vllm" --tag "$NATIVE" "$WORK/vllm"

snapshot=$(mktemp -d)
trap 'rm -rf -- "$snapshot"' EXIT
in_box() {
  docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges:true \
    --user "$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/src/src \
    -v "$WORK/src:/src:ro" --entrypoint python3 "$BASE" -c "$1"
}
from="import sys; from pathlib import Path; from nemotron_voicechat_runtime.public_runtime_identity import"
in_box "$from public_runtime_recipe_snapshot as f; sys.stdout.buffer.write(f(Path('/src')))" >"$snapshot/recipe-snapshot.json"
read -r source payload recipe < <(in_box "$from public_runtime_source_sha256 as a, public_runtime_payload_sha256 as b, public_runtime_recipe_sha256 as c; r=Path('/src'); print(a(r), b(r), c(r))")

docker build --platform linux/arm64 --progress plain \
  --build-context "voicechat_recipe_snapshot=$snapshot" \
  --build-arg "NATIVE_IMAGE=$NATIVE" \
  --build-arg "VOICECHAT_SOURCE_SHA256=$source" \
  --build-arg "VOICECHAT_PAYLOAD_SHA256=$payload" \
  --build-arg "VOICECHAT_RECIPE_SHA256=$recipe" \
  --label org.mcp-pel=voicechat-build \
  --file "$WORK/src/container/Dockerfile.public-runtime" --tag "$IMAGE" "$WORK/src"
docker image inspect --format '{{.Id}} {{.Size}}' "$IMAGE"
