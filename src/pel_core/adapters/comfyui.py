"""The ComfyUI adapter (P5.4): MCP-PEL's own ComfyUI with one reviewed workflow template.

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


def load_template(path: Path = TEMPLATE, digest: str = TEMPLATE_SHA256) -> dict[str, Any]:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise AdapterRefused("template_changed")
    return dict(json.loads(data))


def fill(template: Mapping[str, Any], request: Txt2Img) -> dict[str, Any]:
    """Replace each ``$name`` placeholder with the typed value; anything else is copied as is."""
    values = {f"${k}": v for k, v in request.model_dump().items()}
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
    ) -> None:
        if _LOOPBACK.fullmatch(base_url) is None:
            raise ValueError("the ComfyUI adapter talks to loopback only")
        self._base = base_url
        self._profile = profile
        self._checkpoints = checkpoints
        self._manifest = manifest or load_manifest(MANIFEST)
        self._transport = transport
        self._poll = poll
        self._timeout = timeout_seconds
        self._verified: tuple[int, int, int] | None = None
        """(inode, size, mtime) of the checkpoint file last verified by SHA-256."""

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
        return httpx2.Client(transport=self._transport, timeout=30.0, follow_redirects=False)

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
        except (AdapterRefused, OSError, ValueError):
            reasons.append("template_changed")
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
        return HealthStatus(healthy=True)

    def stop(self) -> None:
        subprocess.run(  # noqa: S603 - fixed argv to a reviewed profile in this repository
            [str(self._profile), "stop"], check=False, capture_output=True, timeout=120
        )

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
