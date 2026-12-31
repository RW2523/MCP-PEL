"""Video jobs (W3, ADR-0038): Wan 2.2 TI2V 5B on MCP-PEL's ComfyUI with reviewed templates.

The job owner's identity is re-resolved at each attempt. The caller chooses only typed values
(aspect ratio, resolution, duration, frame rate, steps, seed, prompt); the template and the model
are fixed. For image-to-video the start image is the owner's own stored PNG, read here and passed
to the confined step. The video is checked as an MP4 and stored as the owner's private artifact;
only its handle leaves the server.
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from datetime import timedelta
from typing import Any

from pel_core.adapters import AdapterCanceled, AdapterRefused
from pel_core.adapters.comfyui import frames_for
from pel_core.adapters.lifecycle import LifecycleManager, NotReady
from pel_core.artifacts import ArtifactRefused, ArtifactStore, QuotaExceeded
from pel_core.jobs.ask import Owners
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.images import IMAGE_APP
from pel_core.jobs.inference import RETRY_LATER
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, Deferred, HandlerFailed
from pel_core.media import MediaRefused, check_mp4
from pel_core.registry.video import SIZES
from pel_core.system.heat import HeatGuard

GENERATE_VIDEO = "generate_video"
GENERATE_VIDEO_FROM_IMAGE = "generate_video_from_image"
VIDEO_TTL = timedelta(days=7)
WORKFLOWS = {GENERATE_VIDEO: "txt2video-wan22-5b-v1",
             GENERATE_VIDEO_FROM_IMAGE: "img2video-wan22-5b-v1"}  # fmt: skip


def video_parameters(request: Mapping[str, Any]) -> dict[str, Any]:
    """The adapter's typed parameters from a job's choices (defaults: 480p 16:9, 3 s, 24 fps)."""
    width, height = SIZES[(str(request.get("resolution", "480p")),
                           str(request.get("aspect_ratio", "16:9")))]  # fmt: skip
    fps = int(request.get("fps", 24))
    parameters: dict[str, Any] = {
        "prompt": str(request["prompt"]),
        "width": width, "height": height, "fps": fps,
        "length": frames_for(int(request.get("duration_seconds", 3)), fps),
        "steps": int(request.get("steps", 20)), "seed": int(request.get("seed", 0)),
    }  # fmt: skip
    if request.get("negative_prompt"):
        parameters["negative_prompt"] = str(request["negative_prompt"])
    return parameters


class GenerateVideo:
    def __init__(
        self, lifecycle: LifecycleManager, artifacts: ArtifactStore, owners: Owners,
        capability: str = GENERATE_VIDEO, app_id: str = IMAGE_APP, heat: HeatGuard | None = None,
    ) -> None:  # fmt: skip
        self._lifecycle = lifecycle
        self._artifacts = artifacts
        self._owners = owners
        self._capability = capability
        self._app = app_id
        self._heat = heat

    def _paced(self, should_cancel: Callable[[], bool]) -> AbstractContextManager[None]:
        """Minutes of full GPU load overheat the Spark: hold the program still while it is hot."""
        adapter = self._lifecycle.adapter(self._app)
        pause, resume = getattr(adapter, "pause", None), getattr(adapter, "resume", None)
        if self._heat is None or pause is None or resume is None:
            return nullcontext()
        return self._heat.pacing(pause, resume, should_cancel)

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        ctx = self._owners.resolve_job_owner(
            user_id=job.user_id, tenant_id=job.tenant_id, agent_id=job.agent_id,
            client_id=job.client_id, grant_id=job.grant_id, job_id=job.id, until=job.deadline,
        )  # fmt: skip
        if ctx is None:
            raise HandlerFailed("not_authorized")
        parameters = video_parameters(job.request)
        operation = "comfyui.txt2video"
        if self._capability == GENERATE_VIDEO_FROM_IMAGE:
            artifact_id = str(job.request["artifact_id"])
            record = self._artifacts.describe(ctx, artifact_id)
            if record is None or record.media_type != "image/png":
                raise HandlerFailed("artifact_not_found")
            if record.label not in ("L0", "L1", "L2"):
                raise HandlerFailed("label_not_allowed")  # L3+ never reaches a model
            data = self._artifacts.read(ctx, artifact_id)
            if data is None:
                raise HandlerFailed("artifact_not_found")
            parameters["image_png_base64"] = base64.b64encode(data).decode()
            operation = "comfyui.img2video"
        if should_cancel():
            raise Canceled
        try:
            lease = self._lifecycle.ensure_ready(self._app, holder=job.id)
        except NotReady as not_ready:
            if not_ready.reason in RETRY_LATER:
                raise Deferred(f"app_{not_ready.reason}") from None
            raise HandlerFailed(f"app_{not_ready.reason}") from None
        abandoned = True  # until the program has answered, it may still work on this job
        try:
            with self._paced(should_cancel):
                output = (
                    self._lifecycle.adapter(self._app)
                    .execute(operation, parameters, grant, should_cancel=should_cancel)
                    .output
                )
            abandoned = False
        except AdapterCanceled:
            raise Canceled from None
        except AdapterRefused as refused:
            raise HandlerFailed(f"adapter_{refused}") from None
        finally:
            self._lifecycle.release(lease, abandoned=abandoned)
        try:
            video = base64.b64decode(str(output["mp4_base64"]), validate=True)
            check_mp4(video)
            record = self._artifacts.put(
                ctx, video, media_type="video/mp4", label="L2", ttl=VIDEO_TTL, job_id=job.id
            )
        except QuotaExceeded:
            raise HandlerFailed("storage_quota") from None
        except (MediaRefused, ArtifactRefused, ValueError):
            raise HandlerFailed("unusable_video") from None
        frames, fps = int(output["frames"]), int(output["fps"])
        return {
            "artifact_id": record.id, "width": int(output["width"]),
            "height": int(output["height"]), "frames": frames, "fps": fps,
            "duration_seconds": round(frames / fps, 2), "seed": int(output["seed"]),
            "workflow": WORKFLOWS[self._capability],
        }  # fmt: skip
