"""Handlers for the artifact capabilities (P5.1). Called by GatewayService after identity and
the policy check. Ownership is checked by the store; someone else's artifact is answered exactly
like one that does not exist."""

from __future__ import annotations

import base64
import binascii
from datetime import timedelta
from typing import Annotated, Any, Literal

from pydantic import Field, JsonValue

from pel_core.artifacts import ArtifactRecord, ArtifactRefused, ArtifactStore, QuotaExceeded
from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.media import (
    DOCX,
    JPEG,
    PDF,
    PPTX,
    WAV,
    XLSX,
    MediaRefused,
    check_document,
    check_pptx,
    check_text,
    check_wav,
    sanitize_jpeg,
    sanitize_png,
)
from pel_core.registry.artifacts import MAX_UPLOAD_BASE64, MAX_VIDEO_BASE64
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.video import Video, VideoFailed

Payload = dict[str, JsonValue]


class StoreRequest(Contract):
    media_type: Literal[
        "image/png",
        "image/jpeg",
        "text/plain",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "audio/wav",
        "video/mp4",
    ]
    content_base64: Annotated[str, Field(min_length=4, max_length=MAX_VIDEO_BASE64)]
    label: Literal["L1", "L2", "L3"] = "L2"
    ttl_days: Annotated[int, Field(ge=1, le=30)] = 7


class NoArguments(Contract):
    pass


class ArtifactRef(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]


def _invalid() -> PelError:
    return PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)


def _record(record: ArtifactRecord) -> Payload:
    return {
        "artifact_id": record.id,
        "media_type": record.media_type,
        "size_bytes": record.size_bytes,
        "label": record.label,
        "expires_at": record.expires_at.isoformat().replace("+00:00", "Z"),
    }


class ArtifactTools:
    def __init__(self, store: ArtifactStore, video: Video | None = None) -> None:
        self.store = store
        self._video = video

    def store_artifact(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(StoreRequest, arguments, max_bytes=MAX_VIDEO_BASE64 + 1_000)
        is_video = request.media_type == "video/mp4"
        if not is_video and len(request.content_base64) > MAX_UPLOAD_BASE64:
            raise _invalid()
        try:
            data = base64.b64decode(request.content_base64, validate=True)
        except (binascii.Error, ValueError):
            raise _invalid() from None
        try:
            if request.media_type == "image/png":
                data, _ = sanitize_png(data)
            elif request.media_type == JPEG:
                data, _ = sanitize_jpeg(data)  # without its metadata (ADR-0049)
            elif request.media_type == WAV:
                data, _ = check_wav(data)  # the sound only (ADR-0050)
            elif is_video:  # rebuilt in a confined step, never opened here (ADR-0051)
                if self._video is None:
                    raise _invalid()
                data, _ = self._video.clean(data)
            elif request.media_type == PPTX:
                check_pptx(data)  # as a zip only; parsed only in the sandbox (ADR-0025)
            elif request.media_type in (PDF, DOCX, XLSX):
                check_document(request.media_type, data)  # read only in a confined step (F1)
            else:
                data = check_text(data).encode("utf-8")
            record = self.store.put(
                ctx,
                data,
                media_type=request.media_type,
                label=request.label,
                ttl=timedelta(days=request.ttl_days),
            )
        except QuotaExceeded:
            raise PelError(ErrorCode.QUOTA_EXCEEDED, ReasonCode.QUOTA_EXCEEDED) from None
        except (MediaRefused, ArtifactRefused, VideoFailed):
            raise _invalid() from None
        return _record(record)

    def list_artifacts(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(NoArguments, arguments)
        return {"artifacts": [_record(r) for r in self.store.list_for_owner(ctx)]}

    def delete_artifact(self, ctx: TrustedContext, arguments: Any) -> Payload:
        artifact_id = parse_arguments(ArtifactRef, arguments).artifact_id
        if not self.store.delete(ctx, artifact_id):
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        return {"artifact_id": artifact_id, "deleted": True}
