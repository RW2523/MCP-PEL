"""P3.4 private artifact store against the real PostgreSQL, in a temporary directory."""

from __future__ import annotations

import os
import stat
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, exc, text

from pel_core.artifacts import TEMP_PREFIX, ArtifactRefused, ArtifactStore
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.synthetic import TENANT_A, TENANT_B

pytestmark = pytest.mark.services


class ShiftClock:
    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset

    def advance(self, **delta: float) -> None:
        self.offset += timedelta(**delta)


def who(
    user: str = "user-analyst-a", tenant: str = TENANT_A, agent: str | None = None
) -> TrustedContext:
    now = datetime.now(UTC)
    extra: dict[str, Any] = (
        {"agent_id": agent, "delegation_parent": "user-employee-a"} if agent else {}
    )
    return TrustedContext(
        user_id=user,
        tenant_id=tenant,
        roles=frozenset({"financial_analyst"}),
        client_id="pel-test-runner",
        device_id="device-test-runner",
        device_enrolled=True,
        session_id="sess-test",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(hours=2),
        policy_version="pv-test",
        **extra,
    )


@pytest.fixture
def clock() -> ShiftClock:
    return ShiftClock()


@pytest.fixture
def store(app_engine: Engine, tmp_path: Path, clock: ShiftClock) -> ArtifactStore:
    return ArtifactStore(app_engine, tmp_path / "artifacts", clock)


def put(store: ArtifactStore, data: bytes = b'{"value": 1}', **kwargs: Any) -> Any:
    return store.put(
        kwargs.pop("owner", who()),
        data,
        media_type=kwargs.pop("media_type", "application/json"),
        label=kwargs.pop("label", "L1"),
        ttl=kwargs.pop("ttl", timedelta(hours=1)),
        **kwargs,
    )


def test_round_trip_and_on_disk_protection(store: ArtifactStore, tmp_path: Path) -> None:
    record = put(store, b"hello artifact", media_type="text/plain")
    assert record.id.startswith("art-")
    assert store.read(who(), record.id) == b"hello artifact"
    directory = tmp_path / "artifacts"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    files = list(directory.iterdir())
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert record.id not in files[0].name  # the handle is not the file name


def test_only_the_owner_can_read_describe_or_delete(store: ArtifactStore) -> None:
    record = put(store)
    for other in (
        who("user-employee-a"),
        who("user-analyst-b", TENANT_B),
        who(agent="agent-ext-1"),
    ):
        assert store.read(other, record.id) is None
        assert store.describe(other, record.id) is None
        assert not store.delete(other, record.id)
    assert store.read(who(), record.id) is not None


@pytest.mark.parametrize(
    "handle",
    ["art-" + "0" * 32, "../../etc/passwd", "art-../../x", "", "art-" + "g" * 32, "x" * 500],
)
def test_unknown_or_hostile_handles_read_as_nothing(store: ArtifactStore, handle: str) -> None:
    put(store)
    assert store.read(who(), handle) is None


def test_expired_and_deleted_artifacts_read_as_nothing(
    store: ArtifactStore, clock: ShiftClock
) -> None:
    short = put(store, ttl=timedelta(seconds=30))
    gone = put(store)
    assert store.delete(who(), gone.id)
    assert store.read(who(), gone.id) is None
    clock.advance(seconds=31)
    assert store.read(who(), short.id) is None


def test_a_changed_file_is_refused(
    store: ArtifactStore, app_engine: Engine, tmp_path: Path
) -> None:
    record = put(store, b"original bytes")
    with app_engine.connect() as db:
        name = db.execute(
            text("SELECT storage_name FROM pel.artifacts WHERE id = :i"), {"i": record.id}
        ).scalar_one()
    (tmp_path / "artifacts" / name).write_bytes(b"replaced bytes")
    assert store.read(who(), record.id) is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"media_type": "text/html"},
        {"media_type": "application/x-sh"},
        {"ttl": timedelta(0)},
        {"ttl": timedelta(days=31)},
    ],
)
def test_refused_writes_leave_nothing_behind(
    store: ArtifactStore, tmp_path: Path, kwargs: dict[str, Any]
) -> None:
    with pytest.raises(ArtifactRefused):
        put(store, **kwargs)
    assert list((tmp_path / "artifacts").iterdir()) == []


def test_oversized_artifacts_are_refused(store: ArtifactStore) -> None:
    with pytest.raises(ArtifactRefused):
        put(store, b"x" * (16 * 1024 * 1024 + 1))


def test_a_failed_record_insert_removes_the_file(store: ArtifactStore, tmp_path: Path) -> None:
    with pytest.raises(exc.IntegrityError):
        put(store, job_id="job-" + "f" * 32)  # no such job: the foreign key refuses
    assert list((tmp_path / "artifacts").iterdir()) == []


def test_sweep_removes_expired_orphan_and_temporary_files(
    store: ArtifactStore, clock: ShiftClock, tmp_path: Path
) -> None:
    directory = tmp_path / "artifacts"
    keep = put(store, b"keep me", ttl=timedelta(hours=2))
    expire = put(store, b"expire me", ttl=timedelta(seconds=30))
    orphan = directory / ("ab" * 24)
    orphan.write_bytes(b"no record")
    temp = directory / f"{TEMP_PREFIX}leftover"
    temp.write_bytes(b"crashed write")
    young_temp = directory / f"{TEMP_PREFIX}in-progress"
    old = time.time() - 3600
    for path in (orphan, temp):
        os.utime(path, (old, old))
    young_temp.write_bytes(b"still writing")
    clock.advance(seconds=31)
    counts = store.sweep()
    assert counts == {"expired": 1, "orphans": 1, "temporary": 1}
    assert not orphan.exists()
    assert not temp.exists()
    assert young_temp.exists()  # a write may still be in progress
    assert store.read(who(), keep.id) == b"keep me"
    assert store.read(who(), expire.id) is None


def test_readers_never_see_a_partial_write(store: ArtifactStore) -> None:
    payload = os.urandom(4 * 1024 * 1024)
    ids: list[str] = []
    seen_bad: list[int] = []

    def writer() -> None:
        for _ in range(5):
            ids.append(put(store, payload, media_type="image/png").id)

    def reader() -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and len(ids) < 5:
            for artifact_id in list(ids):
                data = store.read(who(), artifact_id)
                if data is not None and data != payload:
                    seen_bad.append(len(data))

    threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert len(ids) == 5
    assert seen_bad == []


@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM pel.artifacts",
        "UPDATE pel.artifacts SET user_id = 'user-employee-a'",
        "UPDATE pel.artifacts SET sha256 = repeat('0', 64)",
        "UPDATE pel.artifacts SET expires_at = now() + interval '10 years'",
    ],
)
def test_the_gateway_role_cannot_reassign_or_alter_artifacts(
    app_engine: Engine, statement: str
) -> None:
    with pytest.raises(exc.ProgrammingError), app_engine.begin() as db:
        db.execute(text(statement))
