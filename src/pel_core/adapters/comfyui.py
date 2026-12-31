"""The ComfyUI adapter (P5.4): MCP-PEL's own ComfyUI with reviewed workflow templates only.

Images (P5.4): SD 1.5 (DreamShaper 8). Video (W3, ADR-0038): Wan 2.2 TI2V 5B, text-to-video and
image-to-video, each one reviewed template; the model files are pinned by SHA-256 and the video
operations exist only when all three are present and verified.

- No graph ever comes from a caller: typed parameters are filled into the reviewed template, whose
  SHA-256 is pinned here and checked when it is loaded. Only the template's placeholders can be
  set, and each has a type and a range.
- Health includes identity: ComfyUI must list exactly the reviewed checkpoint.
- The generated image is read back through ``/view`` using the file name ComfyUI's own history
  reports for this prompt; callers never name files.
- Cancellation touches only this job's prompt: deleted from the queue if it is waiting,
  interrupted only if it is the one running now.
- Loopback only; no redirects.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx2
from pydantic import Field, ValidationError

from pel_core import loopback
from pel_core.adapters.base import AdapterCanceled, AdapterRefused
from pel_core.adapters.contracts import (
    AdapterManifest,
    CompatibilityReport,
    HealthStatus,
    RunResult,
)
from pel_core.adapters.manifests import load_manifest
from pel_core.jobs.grants import SignedGrant
from pel_core.schemas import Contract

REPO = Path(__file__).resolve().parents[3]
MANIFEST = REPO / "adapters" / "manifests" / "comfyui.toml"
PROFILE = REPO / "deploy" / "model-profiles" / "comfyui.sh"
TEMPLATE = REPO / "deploy" / "comfyui" / "templates" / "txt2img-sd15-v1.json"
TEMPLATE_SHA256 = (
    "e90b80344b1d8d909a46582974a0071176c5e9cb69e53d72be2c3d2becf1e331"  # pragma: allowlist secret
)
CHECKPOINTS = Path.home() / ".local" / "share" / "mcp-pel" / "comfyui" / "models" / "checkpoints"
CHECKPOINT = "DreamShaper_8_pruned.safetensors"
CHECKPOINT_BYTES = 2_132_625_894
CHECKPOINT_SHA256 = (
    "879db523c30d3b9017143d56705015e15a2cb5628762c11d086fed9538abd7fd"  # pragma: allowlist secret
)
"""From ``deploy/model-profiles/comfyui-models.lock.json``; a test keeps the two equal."""
OUTPUT_NODE = "9"
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MODELS = CHECKPOINTS.parent
_T2V_SHA = (
    "a1c1e8115845fb64f79deacff1547f87274cf76055e4be3b94eeb0e63c9aaf6e"  # pragma: allowlist secret
)
_I2V_SHA = (
    "c77375a5e7e4240667f62963cb6fd02d68f5d990a91dc02d96607591277a7d6b"  # pragma: allowlist secret
)
VIDEO_TEMPLATES = {
    "comfyui.txt2video": (REPO / "deploy/comfyui/templates/txt2video-wan22-5b-v1.json", _T2V_SHA),
    "comfyui.img2video": (REPO / "deploy/comfyui/templates/img2video-wan22-5b-v1.json", _I2V_SHA),
}
_UNET_SHA = (
    "456f901338bd9eadbded3828b819109a9b68e8a525ca5cf8d0049a69fcfeca1e"  # pragma: allowlist secret
)
_VAE_SHA = (
    "e40321bd36b9709991dae2530eb4ac303dd168276980d3e9bc4b6e2b75fed156"  # pragma: allowlist secret
)
_TEXT_SHA = (
    "c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68"  # pragma: allowlist secret
)
VIDEO_FILES = {
    "diffusion_models": ("wan2.2_ti2v_5B_fp16.safetensors", 9_999_658_848, _UNET_SHA),
    "vae": ("wan2.2_vae.safetensors", 1_409_400_960, _VAE_SHA),
    "text_encoders": ("umt5_xxl_fp8_e4m3fn_scaled.safetensors", 6_735_906_897, _TEXT_SHA),
}
"""Wan 2.2 TI2V 5B (Comfy-Org/Wan-2.2 at 5df3a4a3, Apache-2.0); from the models lock (a test
keeps the two equal)."""
VIDEO_OUTPUT_NODE = "11"
MAX_VIDEO_BYTES = 16 * 1024 * 1024
VIDEO_TIMEOUT_SECONDS = 1800.0
FRAME_RATES = (16, 24)
VideoSize = Literal[480, 640, 704, 832, 960, 1280]
_LOOPBACK = re.compile(r"^http://127\.0\.0\.1:(\d{4,5})$")
Size = Literal[512, 576, 640, 704, 768]


class Txt2Img(Contract):
    prompt: Annotated[str, Field(min_length=1, max_length=500)]
    negative_prompt: Annotated[str, Field(max_length=300)] = "text, watermark, signature"
    width: Size = 512
    height: Size = 512
    steps: Annotated[int, Field(ge=1, le=40)] = 20
    cfg: Annotated[float, Field(ge=1.0, le=15.0)] = 7.0
    seed: Annotated[int, Field(ge=0, le=2**31 - 1)] = 0


class Txt2Video(Contract):
    prompt: Annotated[str, Field(min_length=1, max_length=500)]
    negative_prompt: Annotated[str, Field(max_length=300)] = (
        "blurry, low quality, distorted, deformed, static, text, watermark, subtitles"
    )
    width: VideoSize = 1280
    height: VideoSize = 704
    length: Annotated[int, Field(ge=5, le=121)] = 121
    """Frames; Wan needs a multiple of four plus one."""
    fps: Literal[16, 24] = 24
    steps: Annotated[int, Field(ge=4, le=40)] = 20
    cfg: Annotated[float, Field(ge=1.0, le=10.0)] = 5.0
    seed: Annotated[int, Field(ge=0, le=2**31 - 1)] = 0


class Img2Video(Txt2Video):
    image_png_base64: Annotated[str, Field(min_length=8, max_length=8_000_000)]


def frames_for(seconds: int, fps: int) -> int:
    """The frame count Wan accepts (4k + 1) closest to ``seconds`` at ``fps``, 5 to 121."""
    wanted = seconds * fps
    return max(5, min(121, ((wanted - 1 + 2) // 4) * 4 + 1))


def load_template(path: Path = TEMPLATE, digest: str = TEMPLATE_SHA256) -> dict[str, Any]:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise AdapterRefused("template_changed")
    return dict(json.loads(data))


def fill(template: Mapping[str, Any], request: Txt2Img | Mapping[str, Any]) -> dict[str, Any]:
    """Replace each ``$name`` placeholder with the typed value; anything else is copied as is.
    Every placeholder must be given and every value used, or the template is refused."""
    plain = request.model_dump() if isinstance(request, Contract) else dict(request)
    values = {f"${k}": v for k, v in plain.items()}
    graph: dict[str, Any] = json.loads(json.dumps(template))
    seen = set()
    for node in graph.values():
        for key, value in node["inputs"].items():
            if isinstance(value, str) and value.startswith("$"):
                if value not in values:
                    raise AdapterRefused("template_changed")
                node["inputs"][key] = values[value]
                seen.add(value)
    if seen != set(values):
        raise AdapterRefused("template_changed")
    return graph


class ComfyUIAdapter:
    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8188",
        profile: Path = PROFILE,
        checkpoints: Path = CHECKPOINTS,
        manifest: AdapterManifest | None = None,
        transport: httpx2.BaseTransport | None = None,
        poll: float = 0.5,
        timeout_seconds: float = 300.0,
        video: bool = True,
    ) -> None:
        """``video=False`` is images only: where ComfyUI has the image checkpoint and nothing
        else (the K3s pod), the Wan files on this computer's disk count for nothing."""
        if _LOOPBACK.fullmatch(base_url) is None:
            raise ValueError("the ComfyUI adapter talks to loopback only")
        self._base = base_url
        self._profile = profile
        self._checkpoints = checkpoints
        self._manifest = manifest or load_manifest(MANIFEST)
        self._transport = transport
        self._poll = poll
        self._timeout = timeout_seconds
        self._video_on = video
        self._verified: tuple[int, int, int] | None = None
        """(inode, size, mtime) of the checkpoint file last verified by SHA-256."""
        self._models = checkpoints.parent
        self._video_verified: dict[str, tuple[int, int, int]] = {}

    def video_installed(self) -> bool:
        """The three Wan 2.2 files are present with their reviewed sizes (fast: no hashing). The
        gateway offers the video tools only then; ``check_compatibility`` verifies the hashes."""
        if not self._video_on:
            return False
        for folder, (name, size, _) in VIDEO_FILES.items():
            path = self._models / folder / name
            try:
                if not path.is_file() or path.stat().st_size != size:
                    return False
            except OSError:
                return False
        return True

    def video_available(self) -> bool:
        """All three Wan 2.2 files present and matching their SHA-256 (W3, ADR-0038). Hashing
        18 GB takes about a minute, so a verified file is remembered by inode, size and mtime."""
        if not self._video_on:
            return False
        for folder, (name, size, digest) in VIDEO_FILES.items():
            path = self._models / folder / name
            try:
                info = path.stat()
            except OSError:
                return False
            if not path.is_file() or info.st_size != size:
                return False
            key = (info.st_ino, info.st_size, info.st_mtime_ns)
            if self._video_verified.get(folder) == key:
                continue
            sha = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(16 * 1024 * 1024), b""):
                    sha.update(block)
            if sha.hexdigest() != digest:
                return False
            self._video_verified[folder] = key
        return True

    def _checkpoint_verified(self) -> bool:
        """The reviewed checkpoint, by SHA-256 (R21; size alone before). Hashing 2 GB takes a few
        seconds, so a verified file is remembered until its inode, size or mtime changes."""
        path = self._checkpoints / CHECKPOINT
        try:
            info = path.stat()
        except OSError:
            return False
        if not path.is_file() or info.st_size != CHECKPOINT_BYTES:
            return False
        key = (info.st_ino, info.st_size, info.st_mtime_ns)
        if self._verified == key:
            return True
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                digest.update(block)
        if digest.hexdigest() != CHECKPOINT_SHA256:
            return False
        self._verified = key
        return True

    def _http(self) -> httpx2.Client:
        return loopback.client(transport=self._transport, timeout=30.0)

    def _get_json(self, path: str, **params: str) -> Any:
        with self._http() as http:
            response = http.get(self._base + path, params=params)
        if response.status_code != 200:
            raise AdapterRefused("backend_error")
        return response.json()

    def _post(self, path: str, body: dict[str, Any]) -> httpx2.Response:
        with self._http() as http:
            return http.post(self._base + path, json=body)

    # --- the adapter contract -----------------------------------------------------------

    def manifest(self) -> AdapterManifest:
        return self._manifest

    def check_compatibility(self) -> CompatibilityReport:
        reasons = []
        if not self._profile.is_file():
            reasons.append("profile_missing")
        if not self._checkpoint_verified():
            reasons.append("checkpoint_missing")
        try:
            load_template()
            if self.video_installed():
                for path, digest in VIDEO_TEMPLATES.values():
                    load_template(path, digest)
        except (AdapterRefused, OSError, ValueError):
            reasons.append("template_changed")
        if self.video_installed() and not self.video_available():
            reasons.append("video_model_changed")  # fail closed: images stop too
        return CompatibilityReport(compatible=not reasons, reasons=tuple(reasons))

    def start(self) -> None:
        if self.health().healthy:
            return
        subprocess.run(  # noqa: S603 - fixed argv to a reviewed profile in this repository
            [str(self._profile), "start"], check=True, capture_output=True, timeout=120
        )
        deadline = time.monotonic() + self._manifest.lifecycle.startup_timeout_seconds
        while time.monotonic() < deadline:
            if self.health().healthy:
                return
            time.sleep(self._poll)

    def health(self) -> HealthStatus:
        try:
            self._get_json("/system_stats")
            models = self._get_json("/models/checkpoints")
        except (httpx2.HTTPError, AdapterRefused, ValueError):
            return HealthStatus(healthy=False, detail="not_running")
        if models != [CHECKPOINT]:
            return HealthStatus(healthy=False, detail="model_identity_mismatch")
        if self.video_installed():
            try:  # with video on, ComfyUI must list exactly the reviewed Wan files too
                for folder, (name, _, _) in VIDEO_FILES.items():
                    if self._get_json(f"/models/{folder}") != [name]:
                        return HealthStatus(healthy=False, detail="model_identity_mismatch")
            except (httpx2.HTTPError, AdapterRefused, ValueError):
                return HealthStatus(healthy=False, detail="not_running")
        return HealthStatus(healthy=True)

    def stop(self) -> None:
        subprocess.run(  # noqa: S603 - fixed argv to a reviewed profile in this repository
            [str(self._profile), "stop"], check=False, capture_output=True, timeout=120
        )

    def idle(self) -> bool:
        """Whether nothing is running or waiting. False also when it does not answer: the caller
        then treats it as still working."""
        try:
            queue = self._get_json("/queue")
            return not queue.get("queue_running") and not queue.get("queue_pending")
        except (httpx2.HTTPError, AdapterRefused, ValueError, AttributeError):
            return False

    def pause(self) -> bool:
        """Heat pacing (ADR-0053): hold MCP-PEL's own ComfyUI still. False when it cannot be
        (not running, or K3s mode, whose profile has no pause)."""
        return self._hold("pause")

    def resume(self) -> bool:
        return self._hold("resume")

    def _hold(self, verb: str) -> bool:
        try:
            done = subprocess.run(  # noqa: S603 - fixed argv to a reviewed profile
                [str(self._profile), verb], check=False, capture_output=True, timeout=15
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0

    def execute(
        self,
        operation: str,
        parameters: Mapping[str, Any],
        grant: SignedGrant | None,
        *,
        should_cancel: Callable[[], bool] = lambda: False,
    ) -> RunResult:
        if grant is None:
            raise AdapterRefused("no_grant")
        if operation in VIDEO_TEMPLATES and self._video_on:
            return self._video(operation, parameters, should_cancel)
        if operation != "comfyui.txt2img":
            raise AdapterRefused("unknown_operation")
        try:
            request = Txt2Img.model_validate(dict(parameters), strict=False)
        except ValidationError:
            raise AdapterRefused("invalid_parameters") from None
        graph = fill(load_template(), request)
        try:
            submitted = self._post(
                "/prompt", {"prompt": graph, "client_id": f"pel-{uuid.uuid4().hex}"}
            )
            if submitted.status_code != 200:
                raise AdapterRefused("invalid_graph")
            prompt_id = str(submitted.json()["prompt_id"])
        except (httpx2.HTTPError, ValueError, KeyError, TypeError):
            raise AdapterRefused("backend_error") from None
        try:
            return self._await(prompt_id, request, should_cancel)
        except (httpx2.HTTPError, ValueError, KeyError, IndexError, TypeError):
            # ComfyUI went away or answered nonsense mid-run (R54): a typed refusal, and our own
            # prompt is removed instead of left running.
            self._cancel(prompt_id)
            raise AdapterRefused("backend_error") from None

    def _await(
        self, prompt_id: str, request: Txt2Img, should_cancel: Callable[[], bool]
    ) -> RunResult:
        deadline = time.monotonic() + self._timeout
        while True:
            if should_cancel():
                self._cancel(prompt_id)
                raise AdapterCanceled
            history = self._get_json(f"/history/{prompt_id}").get(prompt_id)
            if history:
                status = (history.get("status") or {}).get("status_str")
                if status == "error":
                    raise AdapterRefused("generation_failed")
                outputs = history.get("outputs") or {}
                if OUTPUT_NODE in outputs:
                    break
            if time.monotonic() > deadline:
                self._cancel(prompt_id)
                raise AdapterRefused("timeout")
            time.sleep(self._poll)
        image = outputs[OUTPUT_NODE]["images"][0]
        if image.get("type") != "output" or not re.fullmatch(
            r"pel_\d{5}_\.png", image.get("filename", "")
        ):
            raise AdapterRefused("unexpected_output")
        with self._http() as http:
            view = http.get(
                self._base + "/view",
                params={"filename": image["filename"], "type": "output", "subfolder": ""},
            )
        if view.status_code != 200 or len(view.content) > MAX_IMAGE_BYTES:
            raise AdapterRefused("backend_error")
        return RunResult(
            output={
                "png_base64": base64.b64encode(view.content).decode(),
                "width": request.width,
                "height": request.height,
                "seed": request.seed,
            }
        )

    # --- video (W3, ADR-0038) ------------------------------------------------------------

    def _video(
        self, operation: str, parameters: Mapping[str, Any], should_cancel: Callable[[], bool]
    ) -> RunResult:
        # The files' hashes are checked by check_compatibility before ComfyUI starts, and health
        # requires ComfyUI to list exactly them; a confined step does not re-read 18 GB.
        model = Img2Video if operation == "comfyui.img2video" else Txt2Video
        try:
            request = model.model_validate(dict(parameters), strict=False)
        except ValidationError:
            raise AdapterRefused("invalid_parameters") from None
        if (request.length - 1) % 4 or request.width % 32 or request.height % 32:
            raise AdapterRefused("invalid_parameters")
        values = request.model_dump(exclude={"image_png_base64"})
        if isinstance(request, Img2Video):
            values["image_name"] = self._upload(request.image_png_base64)
        path, digest = VIDEO_TEMPLATES[operation]
        graph = fill(load_template(path, digest), values)
        try:
            submitted = self._post(
                "/prompt", {"prompt": graph, "client_id": f"pel-{uuid.uuid4().hex}"}
            )
            if submitted.status_code != 200:
                raise AdapterRefused("invalid_graph")
            prompt_id = str(submitted.json()["prompt_id"])
        except (httpx2.HTTPError, ValueError, KeyError, TypeError):
            raise AdapterRefused("backend_error") from None
        try:
            return self._await_video(prompt_id, request, should_cancel)
        except (httpx2.HTTPError, ValueError, KeyError, IndexError, TypeError):
            self._cancel(prompt_id)
            raise AdapterRefused("backend_error") from None

    def _upload(self, png_base64: str) -> str:
        """The start image goes to ComfyUI's private input folder under a fixed random name."""
        try:
            data = base64.b64decode(png_base64, validate=True)
        except ValueError:
            raise AdapterRefused("invalid_parameters") from None
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise AdapterRefused("invalid_parameters")
        name = f"pel-in-{uuid.uuid4().hex}.png"
        try:
            with self._http() as http:
                uploaded = http.post(self._base + "/upload/image",
                                     files={"image": (name, data, "image/png")},
                                     data={"type": "input", "overwrite": "true"})  # fmt: skip
        except httpx2.HTTPError:
            raise AdapterRefused("backend_error") from None
        if uploaded.status_code != 200 or uploaded.json().get("name") != name:
            raise AdapterRefused("backend_error")
        return name

    def _await_video(
        self, prompt_id: str, request: Txt2Video, should_cancel: Callable[[], bool]
    ) -> RunResult:
        deadline = time.monotonic() + VIDEO_TIMEOUT_SECONDS
        while True:
            if should_cancel():
                self._cancel(prompt_id)
                raise AdapterCanceled
            history = self._get_json(f"/history/{prompt_id}").get(prompt_id)
            if history:
                status = (history.get("status") or {}).get("status_str")
                if status == "error":
                    raise AdapterRefused("generation_failed")
                outputs = history.get("outputs") or {}
                if VIDEO_OUTPUT_NODE in outputs:
                    break
            if time.monotonic() > deadline:
                self._cancel(prompt_id)
                raise AdapterRefused("timeout")
            time.sleep(self._poll)
        groups = [e for e in outputs[VIDEO_OUTPUT_NODE].values() if isinstance(e, list)]
        saved = [entry for entries in groups for entry in entries if isinstance(entry, dict)]
        video = next(
            (v for v in saved if re.fullmatch(r"pel_\d{5}_\.mp4", v.get("filename", ""))), None
        )
        if video is None or video.get("type") != "output" or video.get("subfolder", "") != "":
            raise AdapterRefused("unexpected_output")
        with self._http() as http:
            where = {"filename": video["filename"], "type": "output", "subfolder": ""}
            view = http.get(self._base + "/view", params=where)
        if view.status_code != 200 or len(view.content) > MAX_VIDEO_BYTES:
            raise AdapterRefused("video_too_large" if view.status_code == 200 else "backend_error")
        return RunResult(output={
            "mp4_base64": base64.b64encode(view.content).decode(),
            "width": request.width, "height": request.height, "frames": request.length,
            "fps": request.fps, "seed": request.seed,
        })  # fmt: skip

    def _cancel(self, prompt_id: str) -> None:
        """Remove only our own prompt: from the queue if waiting, interrupt only if running."""
        try:
            queue = self._get_json("/queue")
            running = [entry[1] for entry in queue.get("queue_running", [])]
            pending = [entry[1] for entry in queue.get("queue_pending", [])]
            if prompt_id in pending:
                self._post("/queue", {"delete": [prompt_id]})
            elif running == [prompt_id]:
                self._post("/interrupt", {"prompt_id": prompt_id})
        except (httpx2.HTTPError, AdapterRefused, ValueError, IndexError, TypeError):
            return
