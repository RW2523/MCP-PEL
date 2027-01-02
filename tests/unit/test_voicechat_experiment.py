"""The VoiceChat experiment stays apart from the product (ADR-0062)."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROFILE = (ROOT / "deploy/model-profiles/voicechat-11b.sh").read_text()


def _files() -> ModuleType:
    spec = importlib.util.spec_from_file_location("files", ROOT / "tools/voicechat_files.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_nothing_in_the_product_knows_it() -> None:
    found = [
        p for folder in ("src", "adapters", "policies", "pools", "deploy/systemd", "console/src")
        for p in (ROOT / folder).rglob("*")
        if p.is_file() and p.suffix != ".pyc" and b"voicechat" in p.read_bytes().lower()
    ]  # fmt: skip
    assert found == []


def test_the_profile_keeps_no_speech_and_starts_only_what_was_reviewed() -> None:
    command = PROFILE.split("docker run -d", 1)[1]
    assert "--trace-dir" not in command
    assert "/trace" not in command
    assert (
        command.count(":rw") == 2
    )  # /tmp in memory and the compile cache; every model is read-only
    before = PROFILE.split("docker run -d", 1)[0]
    assert "IMAGE_ID_FILE" in before
    assert "voicechat_files.py" in before
    assert "needs the GPU alone" in before
    assert "release|release-fhw8) ;;" in before  # no other folder can be mounted as the weights


def test_every_file_is_pinned_and_a_changed_one_is_noticed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lock = json.loads((ROOT / "deploy/model-profiles/voicechat-models.lock.json").read_text())
    for part in lock["parts"].values():
        assert len(part["revision"]) == 40
        for entry in part["files"].values():
            assert len(entry["sha256"]) == 64
            assert entry["bytes"] > 0
    files = _files()
    small = tmp_path / "lock.json"
    sha = files.hashlib.sha256(b"words").hexdigest()
    small.write_text(json.dumps({"parts": {"a": {"files": {"x": {"bytes": 5, "sha256": sha}}}}}))
    target = tmp_path / "a" / "x"
    assert files.main("check", small, tmp_path) == 1  # missing
    target.parent.mkdir()
    target.write_bytes(b"words")
    assert files.main("check", small, tmp_path) == 0
    target.write_bytes(b"w0rds")
    assert files.main("check", small, tmp_path) == 1
    assert "CHANGED a/x" in capsys.readouterr().out
