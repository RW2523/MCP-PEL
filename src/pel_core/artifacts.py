"""Private artifact store (P3.4, blueprint 13.3 and 9.4).

Bytes live in one owner-only directory outside the repository; PostgreSQL records who owns each
artifact, its digest, label and expiry. Rules:

- **No caller input ever becomes a path.** Files are named by 24 random bytes chosen here; the
  handle given out is a separate random id. Every resolved path is checked to sit directly in the
  store directory.
- **Writes are atomic.** Bytes go to a temporary file (``O_EXCL``, mode 600), are flushed and
  synced, renamed into place, and only then recorded. A reader can never see a partial artifact.
- **Reads are owner-scoped and verified.** Someone else's artifact, an expired or deleted one, and
  a missing one all read as nothing; the digest is checked on every read.
- **Cleanup is explicit.** ``sweep`` removes expired artifacts, files without a record, and stale
  temporary files.
- **Quotas are enforced at write (E1.3, ADR-0020).** Live bytes per person and for the whole store
  are checked under one lock in the same transaction as the record, so concurrent writes cannot
  pass a quota together.

This store grants nothing by itself: callers decide whether a read is permitted. Raw content is
served only by the managed viewer, to its signed-in owner (P8, ``allow_artifact_access``).
"""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from sqlalchemy import Connection, Engine, func, insert, select, text, update

from pel_core.budgets import DiskGuard
from pel_core.clock import Clock
from pel_core.db.tables import artifacts
from pel_core.schemas import TrustedContext

MediaType = Literal[
    "application/json",
    "text/plain",
    "image/png",
    "image/jpeg",  # ADR-0049: a photo of a page, rebuilt without its metadata
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/pdf",  # F1 (ADR-0033): read only in a confined step
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "audio/wav",  # A1 (ADR-0050): rebuilt without anything but the sound
    "video/mp4",  # generated here (ADR-0038), or a recording rebuilt without metadata (ADR-0051)
]
Label = Literal["L0", "L1", "L2", "L3", "L4"]
MAX_ARTIFACT_BYTES = 16 * 1024 * 1024
MEDIA_TYPES = frozenset(MediaType.__args__)  # type: ignore[attr-defined]
MAX_TTL = timedelta(days=30)
TEMP_PREFIX = ".tmp-"
ORPHAN_GRACE = timedelta(minutes=10)


class ArtifactRefused(ValueError):
    """The artifact cannot be stored as asked (size, media type, lifetime)."""


class QuotaExceeded(ArtifactRefused):
    """Storing this would pass the person's or the store's storage quota."""


QUOTA_LOCK = 7_201_001
"""Advisory lock serialising the quota check with the record insert (artifact writes are rare)."""


@dataclass(frozen=True)
class ArtifactRecord:
    id: str
    media_type: str
    size_bytes: int
    sha256: str
    label: str
    created_at: datetime
    expires_at: datetime


class ArtifactStore:
    def __init__(
        self,
        engine: Engine,
        directory: Path,
        clock: Clock,
        *,
        quota_user_bytes: int | None = None,
        quota_total_bytes: int | None = None,
        disk: DiskGuard | None = None,
    ) -> None:
        self._engine = engine
        self._dir = directory
        self._clock = clock
        self.quota_user_bytes = quota_user_bytes
        self.quota_total_bytes = quota_total_bytes
        self.disk = disk
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        if stat.S_IMODE(directory.stat().st_mode) != 0o700:
            raise PermissionError("artifact directory must be owner-only")

    def _path(self, storage_name: str) -> Path:
        if len(storage_name) != 48 or any(c not in "0123456789abcdef" for c in storage_name):
            raise ValueError("invalid storage name")
        path = self._dir / storage_name
        if path.resolve().parent != self._dir.resolve():
            raise ValueError("path escapes the artifact directory")
        return path

    # --- write -------------------------------------------------------------------

    def put(
        self,
        owner: TrustedContext,
        data: bytes,
        *,
        media_type: MediaType,
        label: Label,
        ttl: timedelta,
        job_id: str | None = None,
    ) -> ArtifactRecord:
        if len(data) > MAX_ARTIFACT_BYTES:
            raise ArtifactRefused("artifact too large")
        if media_type not in MEDIA_TYPES:
            raise ArtifactRefused("media type not allowed")
        if not timedelta(0) < ttl <= MAX_TTL:
            raise ArtifactRefused("lifetime out of range")
        with self._engine.connect() as db:  # early check: do not write bytes that cannot stay
            self._check_quota(db, owner, len(data))
        storage_name = secrets.token_hex(24)
        final = self._path(storage_name)
        temp = self._dir / f"{TEMP_PREFIX}{secrets.token_hex(12)}"
        descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, final)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        now = self._clock()
        record = ArtifactRecord(
            id=f"art-{secrets.token_hex(16)}",
            media_type=media_type,
            size_bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            label=label,
            created_at=now,
            expires_at=now + ttl,
        )
        try:
            with self._engine.begin() as db:
                db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": QUOTA_LOCK})
                self._check_quota(db, owner, len(data))  # authoritative, under the lock
                db.execute(
                    insert(artifacts).values(
                        id=record.id,
                        tenant_id=owner.tenant_id,
                        user_id=owner.user_id,
                        agent_id=owner.agent_id,
                        job_id=job_id,
                        media_type=media_type,
                        size_bytes=record.size_bytes,
                        sha256=record.sha256,
                        storage_name=storage_name,
                        label=label,
                        created_at=now,
                        expires_at=record.expires_at,
                    )
                )
        except BaseException:
            final.unlink(missing_ok=True)  # no record, no file
            raise
        return record

    def _check_quota(self, db: Connection, owner: TrustedContext, size: int) -> None:
        if self.disk is not None and not self.disk.ok():
            raise QuotaExceeded("the data disk is nearly full")
        if self.quota_user_bytes is None and self.quota_total_bytes is None:
            return
        live = (artifacts.c.deleted_at.is_(None)) & (artifacts.c.expires_at > self._clock())
        total = func.coalesce(func.sum(artifacts.c.size_bytes), 0)
        if self.quota_user_bytes is not None:
            used = db.execute(select(total).where(
                live, artifacts.c.tenant_id == owner.tenant_id,
                artifacts.c.user_id == owner.user_id)).scalar_one()  # fmt: skip
            if int(used) + size > self.quota_user_bytes:
                raise QuotaExceeded("personal storage quota reached")
        if self.quota_total_bytes is not None:
            used = db.execute(select(total).where(live)).scalar_one()
            if int(used) + size > self.quota_total_bytes:
                raise QuotaExceeded("artifact store quota reached")

    def usage(self) -> dict[str, int]:
        """Live artifacts and their bytes (operator view; no owner detail)."""
        live = (artifacts.c.deleted_at.is_(None)) & (artifacts.c.expires_at > self._clock())
        with self._engine.connect() as db:
            count, size = db.execute(select(func.count(), func.coalesce(
                func.sum(artifacts.c.size_bytes), 0)).where(live)).one()  # fmt: skip
        return {"artifacts": int(count), "bytes": int(size)}

    # --- read ----------------------------------------------------------------------

    def _owned(self, owner: TrustedContext, artifact_id: str) -> tuple[ArtifactRecord, str] | None:
        if not artifact_id.startswith("art-") or len(artifact_id) != 36:
            return None
        statement = select(artifacts).where(
            artifacts.c.id == artifact_id,
            artifacts.c.tenant_id == owner.tenant_id,
            artifacts.c.user_id == owner.user_id,
            artifacts.c.agent_id.is_not_distinct_from(owner.agent_id),
            artifacts.c.deleted_at.is_(None),
            artifacts.c.quarantined_at.is_(None),  # a quarantined job's files are withheld
            artifacts.c.expires_at > self._clock(),
        )
        with self._engine.connect() as db:
            row = db.execute(statement).mappings().first()
        if row is None:
            return None
        record = ArtifactRecord(
            id=row["id"],
            media_type=row["media_type"],
            size_bytes=row["size_bytes"],
            sha256=row["sha256"],
            label=row["label"],
            created_at=row["created_at"],
            expires_at=row["expires_at"],
        )
        return record, row["storage_name"]

    def list_for_owner(self, owner: TrustedContext, limit: int = 100) -> list[ArtifactRecord]:
        """The owner's live artifacts, newest first. Metadata only."""
        statement = (
            select(artifacts)
            .where(
                artifacts.c.tenant_id == owner.tenant_id,
                artifacts.c.user_id == owner.user_id,
                artifacts.c.agent_id.is_not_distinct_from(owner.agent_id),
                artifacts.c.deleted_at.is_(None),
                artifacts.c.quarantined_at.is_(None),
                artifacts.c.expires_at > self._clock(),
            )
            .order_by(artifacts.c.created_at.desc())
            .limit(limit)
        )
        with self._engine.connect() as db:
            rows = db.execute(statement).mappings().all()
        return [
            ArtifactRecord(
                id=row["id"],
                media_type=row["media_type"],
                size_bytes=row["size_bytes"],
                sha256=row["sha256"],
                label=row["label"],
                created_at=row["created_at"],
                expires_at=row["expires_at"],
            )
            for row in rows
        ]

    def describe(self, owner: TrustedContext, artifact_id: str) -> ArtifactRecord | None:
        found = self._owned(owner, artifact_id)
        return None if found is None else found[0]

    def read(self, owner: TrustedContext, artifact_id: str) -> bytes | None:
        """The bytes, only for the owner, unexpired, and only if they still match the digest."""
        found = self._owned(owner, artifact_id)
        if found is None:
            return None
        record, storage_name = found
        try:
            data = self._path(storage_name).read_bytes()
        except FileNotFoundError:
            return None
        if len(data) != record.size_bytes or hashlib.sha256(data).hexdigest() != record.sha256:
            return None
        return data

    # --- delete and sweep ---------------------------------------------------------------

    def delete(self, owner: TrustedContext, artifact_id: str) -> bool:
        found = self._owned(owner, artifact_id)
        if found is None:
            return False
        record, storage_name = found
        with self._engine.begin() as db:
            db.execute(
                update(artifacts)
                .where(artifacts.c.id == record.id, artifacts.c.deleted_at.is_(None))
                .values(deleted_at=self._clock())
            )
        self._path(storage_name).unlink(missing_ok=True)
        return True

    def sweep(self) -> dict[str, int]:
        """Remove expired artifacts, files with no live record, and stale temporary files."""
        now = self._clock()
        counts = {"expired": 0, "orphans": 0, "temporary": 0}
        with self._engine.begin() as db:
            expired = (
                db.execute(
                    update(artifacts)
                    .where(artifacts.c.deleted_at.is_(None), artifacts.c.expires_at <= now)
                    .values(deleted_at=now)
                    .returning(artifacts.c.storage_name)
                )
                .scalars()
                .all()
            )
            live = set(
                db.execute(
                    select(artifacts.c.storage_name).where(artifacts.c.deleted_at.is_(None))
                ).scalars()
            )
        for storage_name in expired:
            path = self._path(storage_name)
            if path.exists():
                path.unlink(missing_ok=True)
                counts["expired"] += 1
        cutoff = (now - ORPHAN_GRACE).timestamp()
        for entry in self._dir.iterdir():
            if not entry.is_file() or entry.stat().st_mtime > cutoff:
                continue  # young files may belong to a write in progress
            if entry.name.startswith(TEMP_PREFIX):
                entry.unlink(missing_ok=True)
                counts["temporary"] += 1
            elif entry.name not in live:
                entry.unlink(missing_ok=True)
                counts["orphans"] += 1
        return counts
