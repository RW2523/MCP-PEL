# ADR-0038: W3 video generation with Wan 2.2 TI2V 5B

Status: Accepted (2026-12-24). Owner decision (2026-12-24): download **Wan 2.2 TI2V 5B** (about
18 GB, Apache-2.0) rather than Wan 2.1 14B (about 70 GB). Requirements:
`docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 15 (mandatory local video generation),
`docs/WORKSPACE_REQUIREMENTS.md` (W3 video interface). References: NVIDIA's `playbook-comfyui`
video workflows (`docs/references/APPLICATION_INTEGRATION_GUIDE.md`).

## Context

MCP-PEL already runs its own hardened ComfyUI 0.28.2 (P5.4) with one reviewed image template.
That image already contains ComfyUI's core Wan nodes (`Wan22ImageToVideoLatent`, `CreateVideo`,
`SaveVideo`) and PyAV with `libx264`, so video needs model files, not new software or custom
nodes. NVIDIA's Spark playbook uses Wan 2.1 14B (about 80 GB peak at 720p); Wan 2.2's 5B model
does text-to-video and image-to-video in one model at a fraction of the memory.

## Decision

1. **Model files**, from `Comfy-Org/Wan-2.2` at revision `5df3a4a3`, each verified by SHA-256
   after download and pinned in `deploy/model-profiles/comfyui-models.lock.json`:
   `wan2.2_ti2v_5B_fp16.safetensors` (diffusion model), `wan2.2_vae.safetensors`,
   `umt5_xxl_fp8_e4m3fn_scaled.safetensors` (text encoder). The profile mounts their folders
   read-only when present.
2. **Two reviewed templates** (`deploy/comfyui/templates/txt2video-wan22-5b-v1.json` and
   `img2video-wan22-5b-v1.json`), core nodes only, hashes pinned in the adapter. A caller never
   sends a graph, a node or a file name: typed values fill the templates' placeholders, and every
   placeholder must be filled.
3. **Choices**: aspect ratio 16:9, 9:16 or 1:1; 480p or 720p (fixed sizes, multiples of 32);
   1–5 seconds; 16 or 24 fps (the frame count is the nearest 4k + 1); steps 4–40; seed; prompt
   and negative prompt. Output: H.264 MP4 named `pel_NNNNN_.mp4`, at most 16 MB.
4. **Model identity**: the gateway offers the video tools only when the three files are present
   with their reviewed sizes. Before ComfyUI starts, the adapter's compatibility check verifies
   all three SHA-256 hashes; a changed file makes ComfyUI incompatible (images stop too: fail
   closed). Health requires ComfyUI to list exactly the reviewed files in each folder. The
   confined step does not re-read the 18 GB.
5. **Tools** (Cedar `local_video_generation_v1`, the same roles as image generation; writes in
   `private_writes_v1`): `generate_video` and `generate_video_from_image` (jobs in the `vision`
   pool, deadline 40 minutes, never re-run after a lost worker because they store an artifact)
   and `list_video_workflows` (read-only). Resource estimates use the existing
   `estimate_job_resources`.
6. **Image-to-video** takes only the caller's own stored PNG at L2 or below (an L3 image never
   reaches a model); the adapter uploads it to ComfyUI's private input folder (a tmpfs) under a
   random fixed name.
7. **Storage and viewing**: the MP4 is checked structurally (`pel_core.media.mp4`: the
   top-level boxes tile the file, a known brand, one `moov`, media data, no metadata boxes) and
   stored as the owner's private L2 artifact for 7 days (migration 0031 allows `video/mp4` from
   jobs; `store_artifact` still refuses uploads). Only its handle leaves over MCP. The managed
   viewer plays it with HTTP byte ranges (Safari needs them), audits a view once, and exports the
   file only on an explicit download.
8. **Workspace**: a Video card on the Knowledge screen (text or start image, aspect, resolution,
   duration, frame rate, progress, stop), through the allowlisted relay.

## Consequences

- One video at a time (the vision pool). A 5-second 720p clip takes minutes on the GB10
  (`docs/BENCHMARKS.md`).
- Not built in W3: `process_video` and `analyze_video` (recorded-video understanding), video
  history beyond the artifact list, regeneration beyond calling again with the same seed.
- A newer Wan or another video model is a reviewed change to the lock, the templates and the
  adapter's pinned hashes, plus a download the owner approves.

## Correction (2026-12-31)

Video is offered only where ComfyUI runs in Docker. The K3s pod has no video files and is images only.
