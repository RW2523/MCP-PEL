"""``transcribe_audio`` and ``generate_audio`` jobs (A1, ADR-0050).

- ``transcribe_audio`` turns one of the caller's own stored WAV recordings into text. As for a
  picture, a file labelled above L2 is not shown to a model and its words do not come back.
- ``generate_audio`` speaks text the caller sent, with a reviewed stock voice. The sound becomes
  the caller's private file; only its handle is returned.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from pel_core.artifacts import ArtifactRefused, ArtifactStore, QuotaExceeded
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.media import WAV
from pel_core.speech.engine import Speech, SpeechCanceled, SpeechFailed

if TYPE_CHECKING:
    from pel_core.jobs.ask import Owners
    from pel_core.jobs.grants import SignedGrant
    from pel_core.jobs.store import Job
    from pel_core.schemas import TrustedContext

TRANSCRIBE_AUDIO = "transcribe_audio"
GENERATE_AUDIO = "generate_audio"
TRANSCRIBABLE_LABELS = frozenset({"L0", "L1", "L2"})
AUDIO_TTL = timedelta(days=7)


def _owner(owners: Owners, job: Job) -> TrustedContext:
    ctx = owners.resolve_job_owner(
        user_id=job.user_id, tenant_id=job.tenant_id, agent_id=job.agent_id,
        client_id=job.client_id, grant_id=job.grant_id, job_id=job.id, until=job.deadline,
    )  # fmt: skip
    if ctx is None:
        raise HandlerFailed("not_authorized")
    return ctx


class TranscribeAudio:
    def __init__(self, speech: Speech, artifacts: ArtifactStore, owners: Owners) -> None:
        self._speech = speech
        self._artifacts = artifacts
        self._owners = owners

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        ctx = _owner(self._owners, job)
        artifact_id = str(job.request["artifact_id"])
        record = self._artifacts.describe(ctx, artifact_id)
        if record is None or record.media_type != WAV:
            raise HandlerFailed("artifact_not_found")
        if record.label not in TRANSCRIBABLE_LABELS:
            raise HandlerFailed("label_not_releasable")
        data = self._artifacts.read(ctx, artifact_id)  # owner-scoped, digest checked
        if data is None:
            raise HandlerFailed("artifact_not_found")
        try:
            heard = self._speech.transcribe(data, should_cancel)
        except SpeechCanceled:
            raise Canceled from None
        except SpeechFailed as failed:
            raise HandlerFailed(f"speech_{failed}"[:48]) from None
        return {
            "artifact_id": artifact_id, "text": heard.text, "truncated": heard.truncated,
            "duration_seconds": heard.seconds, "label": record.label,
        }  # fmt: skip


class GenerateAudio:
    def __init__(self, speech: Speech, artifacts: ArtifactStore, owners: Owners) -> None:
        self._speech = speech
        self._artifacts = artifacts
        self._owners = owners

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        ctx = _owner(self._owners, job)
        voice = str(job.request["voice"])
        try:
            spoken = self._speech.speak(
                str(job.request["text"]), voice, int(job.request["speed_percent"]), should_cancel
            )
        except SpeechCanceled:
            raise Canceled from None
        except SpeechFailed as failed:
            raise HandlerFailed(f"speech_{failed}"[:48]) from None
        _owner(self._owners, job)  # still allowed to keep it
        try:
            record = self._artifacts.put(
                ctx, spoken.wav, media_type="audio/wav", label="L2", ttl=AUDIO_TTL, job_id=job.id
            )
        except QuotaExceeded:
            raise HandlerFailed("storage_quota") from None
        except ArtifactRefused:
            raise HandlerFailed("unusable_audio") from None
        return {"artifact_id": record.id, "voice": voice, "duration_seconds": spoken.seconds}
