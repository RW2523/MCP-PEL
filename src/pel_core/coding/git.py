"""Git for the coder (E3, ADR-0023): plumbing only, fixed arguments, no hooks, no network.

Reading: the copy is taken from the committed tree of the registered branch with ``ls-tree`` and
``cat-file`` (object reads), so no hook, filter, attribute driver or file-system monitor runs, and
nothing uncommitted in the person's working tree is ever read.

Writing: an approved change becomes one commit on a new branch, built in a temporary index with
``read-tree``, ``apply --cached``, ``write-tree``, ``commit-tree`` and ``update-ref`` (which
refuses if the branch exists). The working tree, the checked-out branch and every existing ref
stay as they were. No command here contacts a remote; pushing is not offered at all.

Every command runs as ``/usr/bin/git`` with an empty global and system configuration, a minimal
environment, ``core.hooksPath=/dev/null``, ``core.fsmonitor=false`` and ``protocol.allow=never``.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from pel_core.coding.paths import usable
from pel_core.coding.repositories import CodeRepository

GIT = "/usr/bin/git"
MAX_FILE_BYTES = 256 * 1024
"""A larger file is left out of the copy."""
_OID = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
AUTHOR = ("MCP-PEL coder", "coder@mcp-pel.invalid")
SAFETY = (
    "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "protocol.allow=never",
    "-c", "core.untrackedCache=false", "-c", "commit.gpgSign=false", "-c", "gc.auto=0",
    "-c", "maintenance.auto=false",
)  # fmt: skip

Runner = Callable[..., subprocess.CompletedProcess[bytes]]


class GitError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": "/nonexistent",
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        **(extra or {}),
    }


@dataclass
class Snapshot:
    base: str
    files: dict[str, str]
    """Path → text, for every committed text file the coder may see."""
    executable: frozenset[str] = frozenset()
    skipped: int = 0
    """Files left out: secrets, exclusions, links, submodules, binary or too large."""
    truncated: bool = False
    """The size limits were reached; later files were left out."""
    paths_left_out: set[str] = field(default_factory=set)
    """Committed paths the coder may not write either (it could otherwise overwrite them)."""


class Git:
    def __init__(self, runner: Runner = subprocess.run, timeout: float = 60) -> None:
        self._run = runner
        self._timeout = timeout

    def _git(
        self,
        repo: Path,
        *args: str,
        stdin: bytes | None = None,
        env: Mapping[str, str] | None = None,
    ) -> bytes:
        try:
            done = self._run(
                [GIT, "-C", str(repo), *SAFETY, *args],
                input=stdin if stdin is not None else b"",
                capture_output=True,
                env=_env(env),
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise GitError("git_timeout") from None
        except OSError:
            raise GitError("git_missing") from None
        if done.returncode != 0:
            raise GitError(f"git_{args[0].replace('-', '_')}_failed")
        return done.stdout

    # --- reading ---------------------------------------------------------------------------

    def head(self, repository: CodeRepository) -> str:
        out = self._git(
            repository.path, "rev-parse", "--verify", "--quiet", "--end-of-options",
            f"refs/heads/{repository.branch}^{{commit}}",
        )  # fmt: skip
        oid = out.decode().strip()
        if not _OID.match(oid):
            raise GitError("git_bad_ref")
        return oid

    def snapshot(self, repository: CodeRepository) -> Snapshot:
        base = self.head(repository)
        listing = self._git(repository.path, "ls-tree", "-r", "-z", "--full-tree", base)
        snapshot = Snapshot(base=base, files={})
        wanted: list[tuple[str, str, str]] = []
        for record in listing.split(b"\0"):
            if not record:
                continue
            meta, _, raw_path = record.partition(b"\t")
            mode, kind, oid = meta.decode().split(" ")
            try:
                path = raw_path.decode()
            except UnicodeDecodeError:
                snapshot.skipped += 1
                continue
            if kind != "blob" or mode not in ("100644", "100755"):
                snapshot.skipped += 1  # links and submodules are never followed
                snapshot.paths_left_out.add(path)
                continue
            if usable(path, repository.exclude) is None:
                snapshot.skipped += 1
                snapshot.paths_left_out.add(path)
                continue
            wanted.append((path, oid, mode))
        if not wanted:
            return snapshot
        sizes = self._git(
            repository.path, "cat-file", "--batch-check=%(objectname) %(objectsize)",
            stdin="".join(f"{oid}\n" for _, oid, _ in wanted).encode(),
        ).decode().split("\n")  # fmt: skip
        total = 0
        chosen: list[tuple[str, str, str]] = []
        for (path, oid, mode), line in zip(wanted, sizes, strict=False):
            size = int(line.split(" ")[1]) if line.count(" ") == 1 else MAX_FILE_BYTES + 1
            if size > MAX_FILE_BYTES:
                snapshot.skipped += 1
                snapshot.paths_left_out.add(path)
                continue
            if len(chosen) >= repository.max_files or total + size > repository.max_bytes:
                snapshot.truncated = True
                snapshot.skipped += 1
                snapshot.paths_left_out.add(path)
                continue
            total += size
            chosen.append((path, oid, mode))
        contents = self._git(
            repository.path, "cat-file", "--batch",
            stdin="".join(f"{oid}\n" for _, oid, _ in chosen).encode(),
        )  # fmt: skip
        offset = 0
        executable = set()
        for path, _, mode in chosen:
            end = contents.index(b"\n", offset)
            header = contents[offset:end].decode().split(" ")
            size = int(header[2])
            data = contents[end + 1 : end + 1 + size]
            offset = end + 1 + size + 1
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = None
            if text is None or "\0" in text:
                snapshot.skipped += 1  # binary
                snapshot.paths_left_out.add(path)
                continue
            snapshot.files[path] = text
            if mode == "100755":
                executable.add(path)
        snapshot.executable = frozenset(executable)
        return snapshot

    # --- writing ---------------------------------------------------------------------------

    def commit_change(
        self,
        repository: CodeRepository,
        base: str,
        patch: bytes,
        branch: str,
        message: str,
    ) -> str:
        """One commit with the patch on ``base``, as the new branch ``branch``. Its id."""
        if not _OID.match(base) or not re.fullmatch(r"pel-coder/chg-[0-9a-f]{32}", branch):
            raise GitError("git_bad_arguments")
        repo = repository.path
        self._git(repo, "cat-file", "-e", f"{base}^{{commit}}")
        with tempfile.TemporaryDirectory(prefix="pel-coder-index-") as folder:
            index = {"GIT_INDEX_FILE": str(Path(folder) / "index")}
            self._git(repo, "read-tree", base, env=index)
            self._git(
                repo, "apply", "--cached", "--whitespace=nowarn", "-p1", "-", stdin=patch, env=index
            )
            tree = self._git(repo, "write-tree", env=index).decode().strip()
        name, email = AUTHOR
        identity = {
            "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email,
        }  # fmt: skip
        commit = (
            self._git(
                repo, "commit-tree", "--no-gpg-sign", tree, "-p", base, "-F", "-",
                stdin=message.encode(), env=identity,
            ).decode().strip()
        )  # fmt: skip
        if not _OID.match(commit) or not _OID.match(tree):
            raise GitError("git_bad_object")
        # The empty old value: create only; an existing branch of that name is never moved.
        self._git(repo, "update-ref", "-m", "mcp-pel coder", f"refs/heads/{branch}", commit, "")
        return commit

    def branch_commit(self, repository: CodeRepository, branch: str) -> str | None:
        """The commit a branch points to, or None (for recovery after a crash)."""
        try:
            out = self._git(
                repository.path, "rev-parse", "--verify", "--quiet", "--end-of-options",
                f"refs/heads/{branch}^{{commit}}",
            )  # fmt: skip
        except GitError:
            return None
        oid = out.decode().strip()
        return oid if _OID.match(oid) else None

    def first_parent(self, repository: CodeRepository, commit: str) -> str | None:
        if not _OID.match(commit):
            return None
        try:
            out = self._git(
                repository.path, "rev-parse", "--verify", "--quiet", "--end-of-options",
                f"{commit}^1",
            )  # fmt: skip
        except GitError:
            return None
        oid = out.decode().strip()
        return oid if _OID.match(oid) else None
