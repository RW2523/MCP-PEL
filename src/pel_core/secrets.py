"""Reading owner-only secret files. Nothing in this module logs or returns a secret's location
together with its value."""

from __future__ import annotations

import stat
from pathlib import Path


class SecretFileError(RuntimeError):
    """A secret file is missing, empty or readable by someone other than its owner."""


def check_owner_only(path: Path) -> None:
    """Raise unless ``path`` exists and no group or other permission bit is set on it."""
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        raise SecretFileError(f"missing secret file: {path.name}") from None
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SecretFileError(f"secret file is readable by others: {path.name}")


def read_secret(directory: Path, name: str) -> str:
    path = directory / name
    check_owner_only(path)
    value = path.read_text(encoding="utf-8").strip()
    if not value:
        raise SecretFileError(f"empty secret file: {name}")
    return value
