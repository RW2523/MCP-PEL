# MCP-PEL's ComfyUI image (P5.4, owner-approved 2026-12-21).
#
# Base: the pinned vLLM image already on this Spark, for its ARM64 PyTorch 2.14 (CUDA 13.2), so no
# second PyTorch is downloaded. Adds ComfyUI v0.28.2 (source tarball sha256 0639223012fd…, copied
# from the build context) and only the Python packages the base lacks, with PyTorch, torchvision,
# torchaudio and numpy held at the base's versions. Non-essential extras (kornia, spandrel,
# PyOpenGL, comfy-angle) are left out. Build context: ~/.local/share/mcp-pel/comfyui/src
FROM vllm/vllm-openai@sha256:edd92a635129b3a31b1594a7a29f607dd15dd2714e1b1af6061ccfdd2e4ff662

COPY ComfyUI-0.28.2 /opt/comfyui
RUN python3 - <<'PY' > /tmp/constraints.txt
import importlib.metadata as m
for name in ("torch", "torchvision", "torchaudio", "numpy", "pillow", "transformers", "pydantic"):
    print(f"{name}=={m.version(name)}")
PY
RUN grep -vE '^(torch|torchvision|torchaudio|kornia|spandrel|PyOpenGL|comfy-angle)([<>=~ ].*)?$' \
        /opt/comfyui/requirements.txt | grep -vE '^\s*(#|$)' > /tmp/requirements.txt \
 && pip install --no-cache-dir -c /tmp/constraints.txt -r /tmp/requirements.txt \
 && pip freeze > /opt/comfyui/.pel-installed.txt \
 && rm -f /tmp/requirements.txt /tmp/constraints.txt
WORKDIR /opt/comfyui
ENTRYPOINT ["python3", "main.py"]
