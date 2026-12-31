"""``generate_image`` (P5.4): MCP-PEL's ComfyUI with the reviewed template; the image becomes a
private artifact of the job's owner and only its handle leaves the server."""

from __future__ import annotations

import base64
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any

from pel_core.adapters import AdapterCanceled, AdapterRefused
from pel_core.adapters.lifecycle import LifecycleManager, NotReady
from pel_core.artifacts import ArtifactRefused, ArtifactStore, QuotaExceeded
from pel_core.jobs.ask import Owners
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.inference import RETRY_LATER
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, Deferred, HandlerFailed
from pel_core.media import MediaRefused, sanitize_png

GENERATE_IMAGE = "generate_image"
IMAGE_APP = "comfyui"
IMAGE_TTL = timedelta(days=7)


class GenerateImage:
    def __init__(
        self,
        lifecycle: LifecycleManager,
        artifacts: ArtifactStore,
        owners: Owners,
        app_id: str = IMAGE_APP,
    ) -> None:
        self._lifecycle = lifecycle
        self._artifacts = artifacts
        self._owners = owners
        self._app = app_id

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        ctx = self._owners.resolve_job_owner(
            user_id=job.user_id,
            tenant_id=job.tenant_id,
            agent_id=job.agent_id,
            client_id=job.client_id,
            grant_id=job.grant_id,
            job_id=job.id,
            until=job.deadline,
        )
        if ctx is None:
            raise HandlerFailed("not_authorized")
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
            output = (
                self._lifecycle.adapter(self._app)
                .execute("comfyui.txt2img", dict(job.request), grant, should_cancel=should_cancel)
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
            clean, info = sanitize_png(base64.b64decode(str(output["png_base64"]), validate=True))
            record = self._artifacts.put(
                ctx, clean, media_type="image/png", label="L2", ttl=IMAGE_TTL, job_id=job.id
            )
        except QuotaExceeded:
            raise HandlerFailed("storage_quota") from None
        except (MediaRefused, ArtifactRefused, ValueError):
            raise HandlerFailed("unusable_image") from None
        return {
            "artifact_id": record.id,
            "width": info.width,
            "height": info.height,
            "seed": int(output["seed"]),
        }
