"""The ComfyUI checkpoint is the reviewed file, by SHA-256 (stabilization R21).

Before the fix only the file size was compared, so any file of the same size passed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from pel_core.adapters import comfyui
from pel_core.adapters.comfyui import ComfyUIAdapter

REPO = Path(__file__).resolve().parents[2]
REVIEWED = b"reviewed checkpoint bytes" * 40


def _adapter(tmp_path: Path, content: bytes, monkeypatch: pytest.MonkeyPatch) -> ComfyUIAdapter:
    monkeypatch.setattr(comfyui, "CHECKPOINT_BYTES", len(REVIEWED))
    monkeypatch.setattr(comfyui, "CHECKPOINT_SHA256", hashlib.sha256(REVIEWED).hexdigest())
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    (checkpoints / comfyui.CHECKPOINT).write_bytes(content)
    profile = tmp_path / "comfyui.sh"
    profile.write_text("")
    return ComfyUIAdapter(profile=profile, checkpoints=checkpoints)


def test_the_pinned_digest_matches_the_lock_file() -> None:
    lock = json.loads((REPO / "deploy/model-profiles/comfyui-models.lock.json").read_text())
    entry = lock["checkpoints"][comfyui.CHECKPOINT]
    assert entry["sha256"] == comfyui.CHECKPOINT_SHA256
    assert entry["bytes"] == comfyui.CHECKPOINT_BYTES


def test_a_same_size_file_with_other_content_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    impostor = bytes(len(REVIEWED))  # same size, different bytes
    report = _adapter(tmp_path, impostor, monkeypatch).check_compatibility()
    assert "checkpoint_missing" in report.reasons


def test_the_reviewed_file_passes_and_a_later_change_is_noticed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = _adapter(tmp_path, REVIEWED, monkeypatch)
    assert "checkpoint_missing" not in adapter.check_compatibility().reasons
    path = tmp_path / "checkpoints" / comfyui.CHECKPOINT
    path.write_bytes(bytes(len(REVIEWED)))  # swapped after the first check
    assert "checkpoint_missing" in adapter.check_compatibility().reasons
