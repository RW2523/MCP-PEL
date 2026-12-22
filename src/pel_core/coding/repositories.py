"""Repositories the coder may work on (E3, ADR-0023): registered by the owner, never by a caller.

The registry is an owner-only TOML file outside the repository (``PEL_CODE_REPOSITORIES``,
default ``~/.config/mcp-pel/coding_repositories.toml``), because paths are machine-specific.
Each entry names one local Git repository, the branch the coder copies, the tenant and the people
who may use it, a label for what it holds, extra paths to keep out, and size limits. A missing
file means no repository; a malformed one stops the gateway from starting.

Who may use an entry is decided twice: the policy permits the ``developer`` role to read code
repositories at all, and the entry lists the tenant and the people for that repository.
"""

from __future__ import annotations

import re
import stat
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from pel_core.coding.paths import safe_path
from pel_core.schemas import TrustedContext

LABELS = ("L0", "L1", "L2", "L3")
RepositoryLabel = Literal["L0", "L1", "L2", "L3"]
_ID = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
_BRANCH = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/-]{0,99}$")
_TENANT = re.compile(r"^[a-z][a-z0-9-]{1,62}$")
_USER = re.compile(r"^[a-z][a-z0-9-]{1,62}$")
_FIELDS = frozenset(
    {"id", "path", "branch", "tenant", "users", "label", "exclude", "test_dir", "max_files",
     "max_bytes", "description"}
)  # fmt: skip
MAX_FILES = 2_000
MAX_BYTES = 8 * 1024 * 1024
FORBIDDEN_ROOTS = (".config/mcp-pel", ".local/share/mcp-pel", ".ssh", ".gnupg", ".aws", ".kube")
"""Under the owner's home: never a repository the coder may copy."""


class RepositoryError(ValueError):
    pass


@dataclass(frozen=True)
class CodeRepository:
    id: str
    path: Path
    branch: str
    tenant: str
    users: frozenset[str]
    label: RepositoryLabel
    exclude: tuple[str, ...]
    test_dir: str
    max_files: int
    max_bytes: int
    description: str = ""

    def allows(self, ctx: TrustedContext) -> bool:
        """The registry's half of the check: same tenant, a listed person, no agent acting."""
        return ctx.tenant_id == self.tenant and ctx.user_id in self.users and ctx.agent_id is None


def _int(raw: Mapping[str, Any], name: str, default: int, high: int) -> int:
    value = raw.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= high:
        raise RepositoryError(f"{name} must be an integer from 1 to {high}")
    return value


def parse_repository(raw: Mapping[str, Any], home: Path) -> CodeRepository:
    unknown = set(raw) - _FIELDS
    if unknown:
        raise RepositoryError(f"unknown fields: {sorted(unknown)}")
    rid = raw.get("id")
    if not isinstance(rid, str) or not _ID.match(rid):
        raise RepositoryError("id must be a short lower-case identifier")
    path_text = raw.get("path")
    if not isinstance(path_text, str) or not path_text.startswith("/"):
        raise RepositoryError(f"{rid}: path must be absolute")
    path = Path(path_text)
    if path.resolve() != path or not (path / ".git").is_dir() or (path / ".git").is_symlink():
        raise RepositoryError(f"{rid}: path must be a resolved Git working copy with a .git folder")
    for root in FORBIDDEN_ROOTS:
        if path.is_relative_to(home / root):
            raise RepositoryError(f"{rid}: path is in a protected folder")
    branch = raw.get("branch", "main")
    if not isinstance(branch, str) or not _BRANCH.match(branch) or ".." in branch:
        raise RepositoryError(f"{rid}: branch is not a plain branch name")
    tenant = raw.get("tenant")
    if not isinstance(tenant, str) or not _TENANT.match(tenant):
        raise RepositoryError(f"{rid}: tenant is required")
    users = raw.get("users")
    if (
        not isinstance(users, list) or not 0 < len(users) <= 50
        or not all(isinstance(u, str) and _USER.match(u) for u in users)
    ):  # fmt: skip
        raise RepositoryError(f"{rid}: users must list 1-50 user ids")
    label = raw.get("label", "L3")
    if label not in LABELS:
        raise RepositoryError(f"{rid}: label must be one of {LABELS}")
    exclude = raw.get("exclude", [])
    if (
        not isinstance(exclude, list) or len(exclude) > 50
        or not all(isinstance(e, str) and 0 < len(e) <= 200 for e in exclude)
    ):  # fmt: skip
        raise RepositoryError(f"{rid}: exclude must list up to 50 patterns")
    test_dir = raw.get("test_dir", "tests")
    if safe_path(test_dir) is None:
        raise RepositoryError(f"{rid}: test_dir must be a plain relative path")
    description = raw.get("description", "")
    if not isinstance(description, str) or len(description) > 300:
        raise RepositoryError(f"{rid}: description must be at most 300 characters")
    return CodeRepository(
        id=rid,
        path=path,
        branch=branch,
        tenant=tenant,
        users=frozenset(users),
        label=cast(RepositoryLabel, label),
        exclude=tuple(exclude),
        test_dir=test_dir,
        max_files=_int(raw, "max_files", 500, MAX_FILES),
        max_bytes=_int(raw, "max_bytes", 2 * 1024 * 1024, MAX_BYTES),
        description=description,
    )


def load_repositories(path: Path, home: Path | None = None) -> dict[str, CodeRepository]:
    """The registered repositories; empty if the file does not exist."""
    if not path.exists():
        return {}
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise RepositoryError("the repository registry must be a regular file")
    if info.st_mode & 0o022:
        raise RepositoryError("the repository registry must not be writable by group or others")
    try:
        raw = tomllib.loads(path.read_text())
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        raise RepositoryError("the repository registry is not valid TOML") from None
    if set(raw) - {"repository"}:
        raise RepositoryError("the registry holds only [[repository]] tables")
    entries = raw.get("repository", [])
    if not isinstance(entries, list) or len(entries) > 50:
        raise RepositoryError("at most 50 repositories")
    repositories: dict[str, CodeRepository] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise RepositoryError("each repository is a table")
        repository = parse_repository(entry, home or Path.home())
        if repository.id in repositories:
            raise RepositoryError(f"duplicate repository {repository.id!r}")
        repositories[repository.id] = repository
    return repositories
