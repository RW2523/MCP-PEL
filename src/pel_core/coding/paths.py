"""Path rules for repository copies (E3, ADR-0023). Standard library only: the sandboxes use it.

A path is a relative POSIX path of plain components. It never names ``.git``, ``.`` or ``..``,
never starts with ``/`` or ``-``, and holds no control characters. Paths that commonly hold
secrets are never copied, shown or written, whatever the repository's own list says.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterable

MAX_PATH_CHARS = 200
MAX_DEPTH = 12
_COMPONENT = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_.+-]{0,99}$")
SECRET_PATTERNS = (
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc", ".npmrc", ".pypirc",
    ".git-credentials", "credentials", "credentials.*", "*.secret", "*.secrets",
)  # fmt: skip
"""Matched against every component, case-insensitively."""


def safe_path(path: object) -> str | None:
    """The path if it is a plain relative path, else None."""
    if not isinstance(path, str) or not 0 < len(path) <= MAX_PATH_CHARS:
        return None
    parts = path.split("/")
    if len(parts) > MAX_DEPTH:
        return None
    for part in parts:
        if part in ("", ".", "..") or part.lower() == ".git" or not _COMPONENT.match(part):
            return None
    return path


def denied(path: str, excludes: Iterable[str] = ()) -> bool:
    """True if the path matches a secret pattern or one of the repository's exclusions."""
    lowered = path.lower()
    for part in lowered.split("/"):
        if any(fnmatch.fnmatchcase(part, pattern) for pattern in SECRET_PATTERNS):
            return True
    for pattern in excludes:
        if fnmatch.fnmatchcase(path, pattern):
            return True
        if pattern.endswith("/**"):  # a whole directory
            folder = pattern[:-3]
            if path == folder or path.startswith(folder + "/"):
                return True
    return False


def usable(path: object, excludes: Iterable[str] = ()) -> str | None:
    """The path if it is safe and not denied, else None."""
    checked = safe_path(path)
    if checked is None or denied(checked, excludes):
        return None
    return checked
