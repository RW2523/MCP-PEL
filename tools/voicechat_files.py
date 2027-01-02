"""Fetch or check the VoiceChat experiment's files (ADR-0062): exact revisions, SHA-256 checked.

    python tools/voicechat_files.py fetch   # needs the owner's OK (about 60 GB)
    python tools/voicechat_files.py check   # no network

A file gets its final name only when its size and SHA-256 are right. Nothing in it is run.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

LOCK = Path(__file__).resolve().parents[1] / "deploy/model-profiles/voicechat-models.lock.json"
ROOT = Path.home() / ".local/share/mcp-pel/models/voicechat-11b"


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch(url: str, target: Path, size: int) -> None:
    # curl's limit counts a redirect's own body as well, so tiny files need some room.
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size >= size:
        return  # complete already: the caller checks it
    subprocess.run(  # noqa: S603  (fixed program, pinned address)
        ["/usr/bin/curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
         "--proto-redir", "=https", "--retry", "8", "--retry-all-errors", "--continue-at", "-",
         "--max-filesize", str(max(size, 1_000_000)), "--output", str(target), url],
        check=True,
    )  # fmt: skip


def main(mode: str, lock: Path = LOCK, root: Path = ROOT) -> int:
    bad = 0
    for part, info in json.loads(lock.read_text())["parts"].items():
        for name, want in info["files"].items():
            final = root / part / name
            if not final.resolve().is_relative_to(root.resolve()):
                raise SystemExit(f"unsafe name in the lock file: {name}")
            if mode == "fetch" and not final.exists():
                partial = final.with_name(final.name + ".partial")
                url = (
                    f"https://huggingface.co/{info['repository']}/resolve/{info['revision']}/{name}"
                )
                fetch(url, partial, want["bytes"])
                if partial.stat().st_size != want["bytes"] or sha256(partial) != want["sha256"]:
                    partial.unlink()
                    print(f"WRONG {part}/{name}: removed", flush=True)
                    bad += 1
                    continue
                partial.chmod(0o444)
                partial.rename(final)
                print(f"ok {part}/{name}", flush=True)
            elif not final.is_file() or final.stat().st_size != want["bytes"]:
                print(f"MISSING {part}/{name}")
                bad += 1
            elif sha256(final) != want["sha256"]:
                print(f"CHANGED {part}/{name}")
                bad += 1
    print("all files are right" if not bad else f"{bad} files are not right")
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:] not in (["fetch"], ["check"]):
        raise SystemExit(__doc__)
    raise SystemExit(main(sys.argv[1]))
