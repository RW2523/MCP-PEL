"""The coder's private copy of a repository (E3, ADR-0023), held by MCP-PEL, never by the model.

Every file operation the agent proposes is a data operation here, checked before it happens:
paths are plain relative paths, never ``.git``, secrets or the repository's exclusions; text only;
bounded sizes. Only running the tests executes anything, and that happens in the agent sandbox
over a copy of these files (``run_tests``). At the end the difference from the committed base is
a Git-compatible unified diff, which a person reviews before it can be applied.
"""

from __future__ import annotations

import difflib
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from pel_core.coding.git import Snapshot
from pel_core.coding.paths import usable
from pel_core.coding.repositories import CodeRepository

MAX_WRITE_CHARS = 64_000
MAX_READ_LINES = 400
MAX_LIST = 300
MAX_MATCHES = 50
MAX_PATTERN = 200
MAX_DIFF_BYTES = 512 * 1024
"""A change larger than this is not proposed."""


class WorkspaceRefused(Exception):
    """An action the workspace will not carry out; ``outcome`` is a fixed code."""

    def __init__(self, outcome: str) -> None:
        super().__init__(outcome)
        self.outcome = outcome


@dataclass
class Workspace:
    repository: CodeRepository
    snapshot: Snapshot
    files: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.files:
            self.files = dict(self.snapshot.files)

    # --- checks ----------------------------------------------------------------------------

    def _path(self, raw: object, *, existing: bool) -> str:
        path = usable(raw, self.repository.exclude)
        if path is None or path in self.snapshot.paths_left_out:
            raise WorkspaceRefused("PATH_REFUSED")
        if existing and path not in self.files:
            raise WorkspaceRefused("NOT_FOUND")
        return path

    def _fits(self, path: str, text: str) -> None:
        if len(text) > MAX_WRITE_CHARS or "\0" in text:
            raise WorkspaceRefused("TOO_LARGE")
        others = sum(len(v.encode()) for k, v in self.files.items() if k != path)
        if others + len(text.encode()) > self.repository.max_bytes:
            raise WorkspaceRefused("TOO_LARGE")
        if path not in self.files and len(self.files) >= self.repository.max_files:
            raise WorkspaceRefused("TOO_MANY_FILES")

    # --- the tools -------------------------------------------------------------------------

    def list_files(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        prefix = arguments.get("prefix", "")
        if set(arguments) - {"prefix"} or not isinstance(prefix, str) or len(prefix) > 200:
            raise WorkspaceRefused("INVALID_ACTION")
        names = sorted(p for p in self.files if p.startswith(prefix))
        return {
            "files": names[:MAX_LIST],
            "total": len(names),
            "truncated": len(names) > MAX_LIST,
            "left_out": self.snapshot.skipped,
        }

    def read_file(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if set(arguments) - {"path", "start_line", "end_line"}:
            raise WorkspaceRefused("INVALID_ACTION")
        path = self._path(arguments.get("path"), existing=True)
        lines = [line.rstrip("\n") for line in _lines(self.files[path])]
        start, end = arguments.get("start_line", 1), arguments.get("end_line", len(lines))
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in (start, end)):
            raise WorkspaceRefused("INVALID_ACTION")
        start = max(1, start)
        end = min(len(lines), end, start + MAX_READ_LINES - 1)
        numbered = "\n".join(f"{n:>5} | {lines[n - 1]}" for n in range(start, end + 1))
        return {
            "path": path,
            "start_line": start,
            "end_line": max(end, start - 1),
            "total_lines": len(lines),
            "text": numbered,
        }

    def search_code(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        pattern, prefix = arguments.get("pattern"), arguments.get("path_prefix", "")
        if (
            set(arguments) - {"pattern", "path_prefix"} or not isinstance(pattern, str)
            or not 0 < len(pattern) <= MAX_PATTERN or not isinstance(prefix, str)
        ):  # fmt: skip
            raise WorkspaceRefused("INVALID_ACTION")
        matches: list[dict[str, Any]] = []
        total = 0
        for path in sorted(self.files):
            if not path.startswith(prefix):
                continue
            for number, line in enumerate(_lines(self.files[path]), start=1):
                if pattern in line:  # a literal search: no regular expressions from the model
                    total += 1
                    if len(matches) < MAX_MATCHES:
                        shown = line.rstrip("\n")[:200]
                        matches.append({"path": path, "line": number, "text": shown})
        return {"matches": matches, "total": total, "truncated": total > MAX_MATCHES}

    def write_file(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        content = arguments.get("content")
        if set(arguments) != {"path", "content"} or not isinstance(content, str):
            raise WorkspaceRefused("INVALID_ACTION")
        path = self._path(arguments.get("path"), existing=False)
        self._fits(path, content)
        created = path not in self.files
        self.files[path] = content
        return {"path": path, "created": created, "lines": len(_lines(content))}

    def replace_in_file(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        old, new = arguments.get("old"), arguments.get("new")
        if (
            set(arguments) != {"path", "old", "new"} or not isinstance(old, str)
            or not isinstance(new, str) or not old
        ):  # fmt: skip
            raise WorkspaceRefused("INVALID_ACTION")
        path = self._path(arguments.get("path"), existing=True)
        count = self.files[path].count(old)
        if count == 0:
            raise WorkspaceRefused("TEXT_NOT_FOUND")
        if count > 1:
            raise WorkspaceRefused("TEXT_NOT_UNIQUE")
        changed = self.files[path].replace(old, new, 1)
        self._fits(path, changed)
        self.files[path] = changed
        return {"path": path, "lines": len(_lines(changed))}

    def delete_file(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if set(arguments) != {"path"}:
            raise WorkspaceRefused("INVALID_ACTION")
        path = self._path(arguments.get("path"), existing=True)
        del self.files[path]
        return {"path": path, "deleted": True}

    def encoded(self) -> dict[str, bytes]:
        """The files as the sandbox receives them."""
        return {path: text.encode() for path, text in self.files.items()}

    # --- the change ------------------------------------------------------------------------

    def changed_paths(self) -> list[str]:
        base = self.snapshot.files
        return sorted(
            p for p in set(base) | set(self.files) if base.get(p) != self.files.get(p)
        )  # fmt: skip

    def diff(self) -> Change | None:
        """The change as a Git-compatible patch, or None when nothing changed."""
        paths = self.changed_paths()
        if not paths:
            return None
        parts: list[str] = []
        added = removed = 0
        for path in paths:
            before, after = self.snapshot.files.get(path), self.files.get(path)
            mode = "100755" if path in self.snapshot.executable else "100644"
            header = [f"diff --git a/{path} b/{path}\n"]
            if before is None:
                header.append(f"new file mode {mode}\n")
            elif after is None:
                header.append(f"deleted file mode {mode}\n")
            old_name = "/dev/null" if before is None else f"a/{path}"
            new_name = "/dev/null" if after is None else f"b/{path}"
            body = list(
                difflib.unified_diff(
                    _lines(before or ""), _lines(after or ""), old_name, new_name, n=3
                )
            )
            for line in body[2:]:
                if line.startswith("+"):
                    added += 1
                elif line.startswith("-"):
                    removed += 1
            parts.append("".join(header) + "".join(_terminated(body)))
        patch = "".join(parts).encode()
        if len(patch) > MAX_DIFF_BYTES:
            raise WorkspaceRefused("CHANGE_TOO_LARGE")
        return Change(
            patch=patch,
            sha256=hashlib.sha256(patch).hexdigest(),
            files=paths,
            added=added,
            removed=removed,
        )


@dataclass(frozen=True)
class Change:
    patch: bytes
    sha256: str
    files: list[str]
    added: int
    removed: int


def _lines(text: str) -> list[str]:
    """Lines ending in their newline; only ``\\n`` ends a line, as in Git (``splitlines`` would
    also split at form feeds and other separators)."""
    parts = text.split("\n")
    out = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return out


def _terminated(body: list[str]) -> list[str]:
    """Mark a last line without a newline the way Git does."""
    out = []
    for line in body:
        if line.endswith("\n"):
            out.append(line)
        else:
            out.append(line + "\n\\ No newline at end of file\n")
    return out
