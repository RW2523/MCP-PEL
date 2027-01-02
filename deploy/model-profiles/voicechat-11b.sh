#!/usr/bin/env bash
# Reviewed profile of the VoiceChat experiment (ADR-0062): NVIDIA NemotronLabs VoiceChat 11B, Pipecat's
# version for the Spark. Not part of the product: no gateway, no microphone, no private data.
#
# Source (read 2027-01-01): pipecat-ai/nemotron-voicechat-dgx-spark @ 587c3e08, src/.../cli.py
# model_container_command. Different here:
#   - the project user instead of root, all capabilities dropped, no new privileges, read-only root;
#   - its own IPC space (theirs shares the host's), memory, process and processor limits;
#   - no outbound route and a dead resolver, as for MCP-PEL's other model servers;
#   - no --trace-dir: the server would write the speech it hears and says to disk;
#   - every model file is checked against the lock file first (tools/voicechat_files.py).
# The server has no sign-in of its own, so it listens on 127.0.0.1 only, and only for a test.
set -euo pipefail

NAME=mcp-pel-voicechat
IMAGE=mcp-pel.local/voicechat:587c3e08
HERE="$(cd "$(dirname "$0")" && pwd)"
IMAGE_ID_FILE="$HERE/voicechat-11b.image-id"
MODELS="$HOME/.local/share/mcp-pel/models/voicechat-11b"
CACHE="$HOME/.local/share/mcp-pel/voicechat-cache"
# release-fhw8 is their production candidate 3 (one more 8-bit layer, faster per step); release is candidate 1.
RELEASE="${VOICECHAT_RELEASE:-release-fhw8}"
case "$RELEASE" in release|release-fhw8) ;; *) echo "refusing: unknown release" >&2; exit 2 ;; esac
POCKET=/models/huggingface/hub/models--kyutai--pocket-tts-without-voice-cloning/snapshots
NETWORK=mcp-pel-noegress
# On all processors the board reached 80 C after 45 s of talk. These ten are the slower, cooler ones; the
# sound decoder still pins itself to two fast ones (EA_CPU_CODEC_CORES). CORES= (empty) uses all.
CORES="${CORES-0-4,10-14}"
# The image is built with CUDA 13.1 and the Spark's driver offers 13.0. NVIDIA's image brings the matching
# user library and its shell start-up file puts it first; we start Python directly, so it is named here.
PY=/usr/local/lib/python3.12/dist-packages
CUDA_LIBRARIES="/usr/local/cuda/compat/lib.real:/usr/local/nvidia/lib64:/usr/local/cuda/lib64:$PY/torch/lib:$PY/torch_tensorrt/lib"
PORT=8786
# Two fast cores decode the sound (their code accepts only fast ones). Theirs, 5 and 6, are neighbours and heat one
# spot; 6 and 16 belong to different groups.
DECODER_CORES="${DECODER_CORES:-6,16}"
# GOMP_SPINCOUNT: their decoder asks for OMP_WAIT_POLICY=ACTIVE itself, so a fast core spins at full speed between
# frames. This limit wins over that: a thread waits awake for a moment, then sleeps.

case "${1:-}" in
  start)
    [ -f "$IMAGE_ID_FILE" ] && [ "$(docker image inspect --format '{{.Id}}' "$IMAGE" 2>/dev/null)" = "$(cat "$IMAGE_ID_FILE")" ] \
      || { echo "refusing: the image is missing or is not the reviewed one" >&2; exit 1; }
    python3 -I "$HERE/../../tools/voicechat_files.py" check >/dev/null \
      || { echo "refusing: model files are missing or changed" >&2; exit 1; }
    for other in mcp-pel-ollama mcp-pel-comfyui mcp-pel-vllm-qwen4 mcp-pel-trtllm; do
      [ -z "$(docker ps -q --filter "name=^${other}")" ] \
        || { echo "refusing: $other is running; VoiceChat needs the GPU alone" >&2; exit 1; }
    done
    docker network inspect "$NETWORK" >/dev/null 2>&1 || docker network create --driver bridge \
      --opt com.docker.network.bridge.enable_ip_masquerade=false --label org.mcp-pel=network "$NETWORK" >/dev/null
    mkdir -p "$CACHE" && chmod 700 "$CACHE"
    docker run -d --init --name "$NAME" \
      --gpus all \
      --network "$NETWORK" --dns 127.0.0.1 \
      -p "127.0.0.1:${PORT}:8786" \
      --user "$(id -u):$(id -g)" \
      --read-only --tmpfs /tmp:rw,size=8g \
      --cap-drop ALL --security-opt no-new-privileges:true \
      --pids-limit 4096 --memory 90g --cpus 14 --shm-size 16g \
      --env-file "$HERE/voicechat-11b.env" \
      -e HOME=/pel-cache -e USER=pel -e LOGNAME=pel -e XDG_CACHE_HOME=/pel-cache \
      -e VLLM_CACHE_ROOT=/pel-cache/vllm -e TRITON_CACHE_DIR=/pel-cache/triton \
      -e TORCHINDUCTOR_CACHE_DIR=/pel-cache/torchinductor -e NUMBA_CACHE_DIR=/pel-cache/numba \
      -e MPLCONFIGDIR=/pel-cache/matplotlib \
      -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/opt/Speech \
      -e "LD_LIBRARY_PATH=$CUDA_LIBRARIES" \
      -e GOMP_SPINCOUNT=100000 -e "EA_CPU_CODEC_CORES=$DECODER_CORES" \
      -e VLLM_NO_USAGE_STATS=1 -e DO_NOT_TRACK=1 \
      -e HF_HOME=/models/huggingface -e HUGGINGFACE_HUB_CACHE=/models/huggingface/hub \
      -e HF_MODULES_CACHE=/tmp/voicechat-hf-modules \
      -v "$CACHE:/pel-cache:rw" \
      -v "$MODELS/parent:/models/voicechat:ro" \
      -v "$MODELS/skeleton:/models/NVIDIA-Nemotron-Nano-9B-v2:ro" \
      -v "$MODELS/$RELEASE:/models/derived:ro" \
      -v "$MODELS/pocket-model:$POCKET/d29db7978e464fb90cb3359ee0c69a273b9142cc:ro" \
      -v "$MODELS/pocket-voice:$POCKET/e041936c75475d350b405bc870bcf7c22da4e9e6:ro" \
      "$IMAGE" \
      ${CORES:+taskset -c "$CORES"} python3 -m nemotron_voicechat_runtime.server \
      --speech-root /opt/Speech \
      --checkpoint-root /models/voicechat \
      --hf-skeleton /models/NVIDIA-Nemotron-Nano-9B-v2 \
      --vllm-manifest /models/derived/manifests/release.json \
      --nano-vllm-path /models/derived/nano \
      --eartts-vllm-path /models/derived/eartts \
      --speaker-name Aria --host 0.0.0.0 --port 8786 >/dev/null
    echo "started $NAME on 127.0.0.1:${PORT}"
    ;;
  stop)
    docker stop --time 20 "$NAME" >/dev/null 2>&1 || true
    docker rm "$NAME" >/dev/null 2>&1 || true
    echo "stopped $NAME"
    ;;
  status)
    docker ps -a --filter "name=^${NAME}$" --format '{{.Names}} {{.Status}} {{.Ports}}'
    ;;
  *)
    echo "usage: $0 start|stop|status" >&2; exit 2 ;;
esac
