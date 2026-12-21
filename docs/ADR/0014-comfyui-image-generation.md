# ADR-0014: Private image generation with ComfyUI (P5.4)

Status: Accepted (2026-12-21). Downloads owner-approved 2026-12-21: ComfyUI v0.28.2 source
(sha256 0639223012fd…, GPL-3.0), its Python dependencies, DreamShaper 8 (sha256 879db523…; a
Stable Diffusion 1.5 derivative, CreativeML OpenRAIL-M use-based restrictions; the repository says
"other", Civitai's permissions allow commercial use of images and derivatives without credit).

## Decision

1. **Playbook `nvidia/comfy-ui` read and adapted**: its host venv install and `--listen 0.0.0.0`
   are not used. ComfyUI runs from an image built on the pinned vLLM image's ARM64 PyTorch 2.14
   (no second PyTorch download), with only the missing packages added and PyTorch held fixed.
2. **The container is hardened like the other model servers**: project user, read-only root, no
   capabilities, no outbound route, loopback 8188, process and memory caps, checkpoints read-only,
   and all writable folders on a private tmpfs. Custom nodes, cloud API nodes and prompt metadata
   in images are disabled by ComfyUI's own flags.
3. **No caller ever sends a graph**: `generate_image` takes typed parameters (prompt, negative
   prompt, sizes from a fixed list, steps ≤ 40, seed) that fill the one reviewed template, pinned
   by SHA-256. A template that adds an unknown placeholder or drops a typed one is refused.
4. **Identity and outputs are checked**: ComfyUI must list exactly the reviewed checkpoint; the
   output is read back by the file name ComfyUI's own history reports, which must match
   `pel_NNNNN_.png`.
5. **Cancellation touches only its own prompt**: deleted from the queue if waiting; `/interrupt`
   only if this prompt is the one running.
6. **The image becomes the owner's private artifact** (L2, 7 days), metadata stripped by the PNG
   check; only the handle and dimensions are returned. Viewing the image is for the managed
   viewer (P8); until then only the owner's own store reads return it.

## Consequences

- On this Spark: ComfyUI ready in 6 s; one 512×512 image in 4–8 s including start; about 5.3 GiB
  held; no metadata in the output; the owner reads the artifact, another user and another tenant
  cannot (the P5 exit gate, with P5.3's cited answer and cross-tenant denial).
- ComfyUI's optional extras (kornia, spandrel) are not installed; nodes needing them do not load.
  Adding templates that need them is a reviewed change.
- The locally built image is pinned by image id, not by a registry digest; rebuilding it gives a
  new id that must be reviewed and updated in the profile and manifest.
