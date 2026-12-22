"""E3 coder (ADR-0023): the repository copy, the workspace tools, the diff, and the local commit.

Git runs for real, against throwaway repositories under ``tmp_path``. The repositories carry the
traps a hostile or careless repository could: hooks, filter drivers, a file-system monitor, a
remote, secrets, links, binaries and uncommitted edits. None of them may fire or leak.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.unit.test_agent_runner import Service, act
from tests.unit.test_workflow_engine import GRANT, Issuer, Owners, Verifier, ctx, job

from pel_core.agents.openshell import ComputeResult, SandboxError
from pel_core.agents.profiles import AgentProfile, ProfileError, parse_profile
from pel_core.agents.runner import AgentRunner, Coding
from pel_core.artifacts import ArtifactRecord
from pel_core.coding.apply import diff_paths, may_use
from pel_core.coding.changes import CodeChange
from pel_core.coding.git import Git, GitError
from pel_core.coding.paths import denied, safe_path, usable
from pel_core.coding.repositories import CodeRepository, RepositoryError, load_repositories
from pel_core.coding.testrun import chosen_pattern, summarize
from pel_core.coding.workspace import Workspace, WorkspaceRefused
from pel_core.inference import StructuredRequest
from pel_core.inference.mock import ScriptedBackend
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.schemas import TrustedContext
from pel_core.workflows.steps import StepRunner

GIT_ENV = {
    "PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
}  # fmt: skip


def git(repo: Path, *args: str, stdin: bytes | None = None) -> str:
    done = subprocess.run(  # noqa: S603 - fixed git binary, test arguments
        ["/usr/bin/git", "-C", str(repo), *args],
        input=stdin, capture_output=True, env=GIT_ENV, check=True,
    )  # fmt: skip
    return done.stdout.decode().strip()


def make_repo(root: Path, files: Mapping[str, bytes | str], *, branch: str = "main") -> Path:
    repo = root / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", branch)
    for path, data in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else data.encode())
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    return repo


def repository(path: Path, **overrides: Any) -> CodeRepository:
    fields: dict[str, Any] = {
        "id": "demo_repo", "path": path, "branch": "main", "tenant": "t",
        "users": frozenset({"u"}), "label": "L2", "exclude": ("private/**",),
        "test_dir": "tests", "max_files": 100, "max_bytes": 200_000,
    }  # fmt: skip
    return CodeRepository(**{**fields, **overrides})


CALC = "def add(a, b):\n    return a + b\n"
TEST = (
    "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
    "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
)
BASE_FILES: dict[str, bytes | str] = {
    "calc.py": CALC,
    "tests/__init__.py": "",
    "tests/test_calc.py": TEST,
    "README.md": "Calculator 1.0\n",
    ".env": "API_KEY=sk-not-a-real-key\n",
    "deploy/server.pem": "-----BEGIN PRIVATE KEY-----\n",  # pragma: allowlist secret
    "private/notes.txt": "excluded by the registry\n",
    "logo.bin": b"\x89PNG\r\n\x1a\n\x00\x00binary",
    "big.txt": "x" * (300 * 1024),
}


# --- paths -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["", "/etc/passwd", "../x", "a/../b", "a//b", "./a", ".git/config", "a/.GIT/x", "-rf",
     "a/-x", "with space.py", "tab\there", "nul\x00", "a\\b", "é.py", "x" * 201,
     "/".join(["a"] * 13)],
)  # fmt: skip
def test_unsafe_paths_are_refused(path: str) -> None:
    assert safe_path(path) is None


@pytest.mark.parametrize("path", ["calc.py", "src/pkg/mod.py", ".github/workflows/ci.yml",
                                  ".gitignore", "tests/__init__.py", "a-b_c.d+e.txt"])  # fmt: skip
def test_plain_paths_are_accepted(path: str) -> None:
    assert safe_path(path) == path


@pytest.mark.parametrize(
    "path",
    [".env", "conf/.env.local", "keys/server.PEM", "id_rsa", "home/.netrc", "a/credentials.json",
     "x.key", "vault.kdbx"],
)  # fmt: skip
def test_secret_looking_paths_are_never_usable(path: str) -> None:
    assert denied(path)
    assert usable(path) is None


def test_registry_exclusions_cover_files_and_folders() -> None:
    assert denied("private/notes.txt", ["private/**"])
    assert denied("private", ["private/**"])
    assert denied("data/x.csv", ["data/*.csv"])
    assert not denied("privateer.py", ["private/**"])


# --- the registry --------------------------------------------------------------------------------


def _registry(tmp_path: Path, body: str, mode: int = 0o600) -> Path:
    path = tmp_path / "coding_repositories.toml"
    path.write_text(body)
    path.chmod(mode)
    return path


def test_the_registry_loads_an_owner_entry(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"a.py": "x = 1\n"})
    path = _registry(
        tmp_path,
        f'[[repository]]\nid = "demo_repo"\npath = "{repo}"\ntenant = "tenant-a"\n'
        'users = ["user-dev-a"]\nlabel = "L1"\nexclude = ["private/**"]\n',
    )
    loaded = load_repositories(path, home=tmp_path / "home")
    entry = loaded["demo_repo"]
    assert (entry.branch, entry.label, entry.test_dir, entry.max_files) == (
        "main",
        "L1",
        "tests",
        500,
    )
    assert load_repositories(tmp_path / "missing.toml") == {}


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ('id = "Bad"', "id"),
        ('path = "relative/repo"', "absolute"),
        ('path = "/nonexistent/repo"', "Git working copy"),
        ('branch = "../main"', "branch"),
        ('branch = "-x"', "branch"),
        ('tenant = ""', "tenant"),
        ("users = []", "users"),
        ('label = "L4"', "label"),
        ('test_dir = "../tests"', "test_dir"),
        ("max_files = 5000", "max_files"),
        ("max_bytes = 0", "max_bytes"),
        ('shell = "bash"', "unknown fields"),
    ],
)
def test_the_registry_refuses_anything_unsafe(tmp_path: Path, entry: str, message: str) -> None:
    repo = make_repo(tmp_path, {"a.py": "x = 1\n"})
    fields = {
        "id": '"demo_repo"', "path": f'"{repo}"', "tenant": '"tenant-a"', "users": '["u-a"]',
    }  # fmt: skip
    key = entry.split(" = ")[0]
    fields[key] = entry.split(" = ", 1)[1]
    body = "[[repository]]\n" + "".join(f"{k} = {v}\n" for k, v in fields.items())
    with pytest.raises(RepositoryError, match=message):
        load_repositories(_registry(tmp_path, body), home=tmp_path / "home")


def test_the_registry_file_must_be_owner_written_and_repos_outside_protected_folders(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    repo = make_repo(home / ".ssh", {"a.py": "x = 1\n"})
    body = (
        f'[[repository]]\nid = "demo_repo"\npath = "{repo}"\ntenant = "tenant-a"\nusers = ["u-a"]\n'
    )
    with pytest.raises(RepositoryError, match="writable"):
        load_repositories(_registry(tmp_path, body, mode=0o664), home=home)
    with pytest.raises(RepositoryError, match="protected"):
        load_repositories(_registry(tmp_path, body), home=home)
    link = tmp_path / "link.toml"
    link.symlink_to(_registry(tmp_path, body))
    with pytest.raises(RepositoryError, match="regular file"):
        load_repositories(link, home=home)


def test_an_entry_admits_only_its_tenant_and_people_never_a_delegated_agent(
    tmp_path: Path,
) -> None:
    entry = repository(tmp_path)
    person = ctx()
    assert entry.allows(person)
    assert not entry.allows(person.model_copy(update={"user_id": "someone-else"}))
    assert not entry.allows(person.model_copy(update={"tenant_id": "other"}))
    assert not entry.allows(person.model_copy(update={"agent_id": "agent-1"}))


# --- the copy -------------------------------------------------------------------------------------


def test_the_copy_holds_committed_text_only_never_secrets_binaries_or_edits(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, BASE_FILES)
    os.symlink("/etc/passwd", repo / "passwd-link")
    git(repo, "add", "passwd-link")
    git(repo, "commit", "-qm", "link")
    (repo / "calc.py").write_text("UNCOMMITTED EDIT\n")  # the person's work in progress
    (repo / "untracked.py").write_text("not committed\n")
    snapshot = Git().snapshot(repository(repo))
    assert sorted(snapshot.files) == ["README.md", "calc.py", "tests/__init__.py",
                                      "tests/test_calc.py"]  # fmt: skip
    assert snapshot.files["calc.py"] == CALC
    left = {".env", "deploy/server.pem", "private/notes.txt", "logo.bin", "big.txt", "passwd-link"}
    assert left <= snapshot.paths_left_out
    assert snapshot.skipped == len(left)
    assert snapshot.base == git(repo, "rev-parse", "main")


def test_size_limits_truncate_the_copy(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {f"m{i}.py": f"x = {i}\n" for i in range(5)})
    snapshot = Git().snapshot(repository(repo, max_files=3))
    assert len(snapshot.files) == 3
    assert snapshot.truncated
    assert snapshot.skipped == 2


def _traps(repo: Path, marker: Path) -> None:
    """Hooks, a filter driver and a file-system monitor, each of which would write ``marker``."""
    script = f"#!/bin/sh\necho fired >> {marker}\ncat\n"
    for hook in ("pre-commit", "post-commit", "reference-transaction", "post-checkout"):
        path = repo / ".git" / "hooks" / hook
        path.write_text(script)
        path.chmod(0o755)
    git(repo, "config", "filter.trap.clean", f"sh -c 'echo fired >> {marker}; cat'")
    git(repo, "config", "filter.trap.smudge", f"sh -c 'echo fired >> {marker}; cat'")
    git(repo, "config", "core.fsmonitor", f"sh -c 'echo fired >> {marker}'")
    (repo / ".gitattributes").write_text("*.py filter=trap\n")


def test_no_hook_filter_or_monitor_runs_when_copying_or_committing(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, BASE_FILES)
    marker = tmp_path / "fired.txt"
    _traps(repo, marker)
    entry = repository(repo)
    snapshot = Git().snapshot(entry)
    workspace = Workspace(entry, snapshot)
    workspace.write_file({"path": "calc2.py", "content": "y = 2\n"})
    change = workspace.diff()
    assert change is not None
    Git().commit_change(entry, snapshot.base, change.patch, "pel-coder/chg-" + "1" * 32, "m\n")
    assert not marker.exists()


def test_a_commit_is_a_new_branch_only_and_reaches_no_remote(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    repo = make_repo(tmp_path, BASE_FILES)
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")
    git(repo, "config", "push.default", "current")
    git(repo, "config", "remote.pushDefault", "origin")
    (repo / "README.md").write_text("work in progress\n")  # an uncommitted edit stays
    head, remote_refs = git(repo, "rev-parse", "HEAD"), git(remote, "show-ref")
    entry = repository(repo)
    snapshot = Git().snapshot(entry)
    workspace = Workspace(entry, snapshot)
    workspace.replace_in_file({"path": "calc.py", "old": "a + b", "new": "b + a"})
    workspace.write_file({"path": "tests/test_more.py", "content": TEST.replace("T(", "U(")})
    workspace.delete_file({"path": "README.md"})
    change = workspace.diff()
    assert change is not None
    branch = "pel-coder/chg-" + "2" * 32
    commit = Git().commit_change(entry, snapshot.base, change.patch, branch, "coder change\n")
    # The new branch holds exactly the workspace; nothing else moved.
    assert git(repo, "rev-parse", f"refs/heads/{branch}") == commit
    assert git(repo, "rev-parse", f"{commit}^1") == snapshot.base
    assert git(repo, "show", f"{commit}:calc.py") + "\n" == CALC.replace("a + b", "b + a")
    assert "README.md" not in git(repo, "ls-tree", "-r", "--name-only", commit)
    assert (
        git(repo, "log", "-1", "--format=%an <%ae>", commit)
        == "MCP-PEL coder <coder@mcp-pel.invalid>"
    )
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert (repo / "README.md").read_text() == "work in progress\n"
    assert git(remote, "show-ref") == remote_refs  # nothing pushed
    # The branch is never moved once it exists.
    with pytest.raises(GitError):
        Git().commit_change(entry, snapshot.base, change.patch, branch, "again\n")
    for bad in ("main", "pel-coder/x", "refs/heads/pel-coder/chg-" + "3" * 32):
        with pytest.raises(GitError, match="bad_arguments"):
            Git().commit_change(entry, snapshot.base, change.patch, bad, "m\n")


def test_diffs_apply_exactly_for_every_kind_of_edit(tmp_path: Path) -> None:
    files: dict[str, bytes | str] = {
        "no_newline.txt": "last line", "crlf.txt": "a\r\nb\r\n", "form_feed.py": "x\x0cy\nz\n",
        "tool.sh": "#!/bin/sh\necho hi\n", "gone.txt": "bye\n",
    }  # fmt: skip
    repo = make_repo(tmp_path, files)
    git(repo, "update-index", "--chmod=+x", "tool.sh")
    git(repo, "commit", "-qm", "exec")
    entry = repository(repo)
    snapshot = Git().snapshot(entry)
    assert snapshot.executable == frozenset({"tool.sh"})
    workspace = Workspace(entry, snapshot)
    workspace.write_file({"path": "no_newline.txt", "content": "still no newline"})
    workspace.replace_in_file({"path": "crlf.txt", "old": "b\r\n", "new": "B\r\nC\r\n"})
    workspace.replace_in_file({"path": "form_feed.py", "old": "z", "new": "w"})
    workspace.replace_in_file({"path": "tool.sh", "old": "hi", "new": "hello"})
    workspace.delete_file({"path": "gone.txt"})
    workspace.write_file({"path": "empty.txt", "content": ""})
    workspace.write_file({"path": "new/deep/file.py", "content": "pass\n"})
    change = workspace.diff()
    assert change is not None
    assert change.files == sorted(change.files)
    assert diff_paths(change.patch) == change.files
    commit = Git().commit_change(
        entry, snapshot.base, change.patch, "pel-coder/chg-" + "4" * 32, "m\n"
    )
    for path, text in workspace.files.items():
        shown = subprocess.run(  # noqa: S603 - fixed git binary, test arguments
            ["/usr/bin/git", "-C", str(repo), "show", f"{commit}:{path}"],
            capture_output=True, env=GIT_ENV, check=True,
        ).stdout.decode()  # fmt: skip
        assert shown == text, path
    tree = git(repo, "ls-tree", "-r", commit)
    assert "100755 blob" in next(line for line in tree.splitlines() if line.endswith("tool.sh"))
    assert "gone.txt" not in tree


def test_an_unchanged_workspace_proposes_nothing(tmp_path: Path) -> None:
    entry = repository(make_repo(tmp_path, BASE_FILES))
    workspace = Workspace(entry, Git().snapshot(entry))
    workspace.write_file({"path": "calc.py", "content": CALC})
    assert workspace.diff() is None


def test_a_patch_with_unusual_headers_is_not_trusted() -> None:
    assert diff_paths(b"diff --git a/x.py b/y.py\n") is None
    assert diff_paths(b"no headers at all\n") is None
    assert diff_paths(b"diff --git a/x.py b/x.py\n--- a/x.py\n") == ["x.py"]


# --- the workspace tools ----------------------------------------------------------------------


@pytest.fixture
def workspace(tmp_path: Path) -> Workspace:
    entry = repository(make_repo(tmp_path, BASE_FILES), max_files=7, max_bytes=40_000)
    return Workspace(entry, Git().snapshot(entry))


def test_reading_and_searching_are_bounded_and_literal(workspace: Workspace) -> None:
    listed = workspace.list_files({})
    assert listed["files"] == sorted(workspace.files)
    assert listed["left_out"] == workspace.snapshot.skipped
    read = workspace.read_file({"path": "calc.py", "start_line": 2, "end_line": 9})
    assert read == {"path": "calc.py", "start_line": 2, "end_line": 2, "total_lines": 2,
                    "text": "    2 |     return a + b"}  # fmt: skip
    found = workspace.search_code({"pattern": "a + b"})  # "+" is not a regular expression
    assert found["matches"] == [{"path": "calc.py", "line": 2, "text": "    return a + b"}]
    assert workspace.search_code({"pattern": ".*"})["total"] == 0


@pytest.mark.parametrize(
    ("tool", "arguments", "outcome"),
    [
        ("read_file", {"path": ".env"}, "PATH_REFUSED"),
        ("read_file", {"path": "logo.bin"}, "PATH_REFUSED"),
        ("read_file", {"path": "missing.py"}, "NOT_FOUND"),
        ("read_file", {"path": "calc.py", "extra": 1}, "INVALID_ACTION"),
        ("read_file", {"path": "calc.py", "start_line": "1"}, "INVALID_ACTION"),
        ("write_file", {"path": "logo.bin", "content": "x"}, "PATH_REFUSED"),
        ("write_file", {"path": "big.txt", "content": "x"}, "PATH_REFUSED"),
        ("write_file", {"path": "private/new.txt", "content": "x"}, "PATH_REFUSED"),
        ("write_file", {"path": "keys/id_ed25519", "content": "x"}, "PATH_REFUSED"),
        ("write_file", {"path": ".git/hooks/pre-commit", "content": "x"}, "PATH_REFUSED"),
        ("write_file", {"path": "../outside.py", "content": "x"}, "PATH_REFUSED"),
        ("write_file", {"path": "a.py", "content": "x" * 64_001}, "TOO_LARGE"),
        ("write_file", {"path": "a.py", "content": "nul\x00"}, "TOO_LARGE"),
        ("write_file", {"path": "a.py"}, "INVALID_ACTION"),
        ("replace_in_file", {"path": "calc.py", "old": "zzz", "new": "y"}, "TEXT_NOT_FOUND"),
        ("replace_in_file", {"path": "tests/test_calc.py", "old": "s", "new": "y"},
         "TEXT_NOT_UNIQUE"),
        ("replace_in_file", {"path": "calc.py", "old": "", "new": "y"}, "INVALID_ACTION"),
        ("delete_file", {"path": "missing.py"}, "NOT_FOUND"),
        ("search_code", {"pattern": ""}, "INVALID_ACTION"),
        ("list_files", {"prefix": 3}, "INVALID_ACTION"),
    ],
)  # fmt: skip
def test_every_unsafe_or_malformed_action_is_refused(
    workspace: Workspace, tool: str, arguments: dict[str, Any], outcome: str
) -> None:
    before = dict(workspace.files)
    with pytest.raises(WorkspaceRefused) as refused:
        getattr(workspace, tool)(arguments)
    assert refused.value.outcome == outcome
    assert workspace.files == before


def test_the_workspace_keeps_to_its_file_and_byte_limits(workspace: Workspace) -> None:
    for i in range(7 - len(workspace.files)):
        workspace.write_file({"path": f"n{i}.py", "content": "x\n"})
    with pytest.raises(WorkspaceRefused, match="TOO_MANY_FILES"):
        workspace.write_file({"path": "one_more.py", "content": "x\n"})
    with pytest.raises(WorkspaceRefused, match="TOO_LARGE"):
        workspace.write_file({"path": "calc.py", "content": "x" * 39_990})


# --- tests in the sandbox -------------------------------------------------------------------------


def test_the_model_chooses_only_a_file_pattern() -> None:  # chosen_pattern
    assert chosen_pattern({}) == "test*.py"
    assert chosen_pattern({"pattern": "test_calc*.py"}) == "test_calc*.py"
    for bad in ({"pattern": "x; rm -rf /"}, {"pattern": "../x.py"}, {"pattern": "test*"},
                {"pattern": 3}, {"command": "pytest"}):  # fmt: skip
        assert chosen_pattern(bad) is None


def test_sandbox_answers_are_reduced_to_fixed_fields() -> None:
    ok = ComputeResult(True, {"outcome": "failed", "tests_run": 2, "failures": 1, "errors": 0,
                              "output": "x" * 9000, "extra": "dropped"}, None, 0.1)  # fmt: skip
    summary = summarize(ok)
    assert set(summary) == {"outcome", "tests_run", "failures", "errors", "output"}
    assert (summary["outcome"], summary["tests_run"], len(summary["output"])) == ("failed", 2, 4000)
    assert summarize(ComputeResult(False, None, "timeout", 1))["outcome"] == "timeout"
    assert summarize(ComputeResult(False, None, "exit_137", 1))["outcome"] == "memory"
    assert summarize(ComputeResult(True, {"outcome": "pwned"}, None, 1))["outcome"] == "crashed"
    assert (
        summarize(ComputeResult(True, {"outcome": "passed", "tests_run": -5}, None, 1))["tests_run"]
        == 0
    )


# --- profiles ---------------------------------------------------------------------------------

CODER = {
    "key": "coder_v9", "description": "test",
    "tools": ["list_files", "read_file", "search_code", "write_file", "replace_in_file",
              "delete_file", "run_tests"],
    "max_turns": 20, "max_seconds": 900, "compute_timeout_seconds": 60, "max_denials": 4,
    "compute_memory_mib": 512,
}  # fmt: skip


def test_a_coder_profile_never_mixes_with_private_data_tools() -> None:
    assert parse_profile(CODER, frozenset()).coding
    for data in ("compute_privately", "compare_privately", "search_documents", "compute"):
        with pytest.raises(ProfileError, match="not both"):
            parse_profile({**CODER, "tools": ["read_file", data]}, frozenset({data}))
    with pytest.raises(ProfileError, match="max_turns"):
        parse_profile({**CODER, "max_turns": 25}, frozenset())
    with pytest.raises(ProfileError, match="max_turns"):  # 20 is only for coders
        parse_profile({**CODER, "tools": ["compute"]}, frozenset())


# --- the coder in the agent loop ----------------------------------------------------------------

CODER_PROFILE = AgentProfile(
    key="coder_v1", description="test",
    tools=("list_files", "read_file", "search_code", "write_file", "replace_in_file",
           "delete_file", "run_tests"),
    max_turns=10, max_seconds=300, compute_timeout_seconds=30, max_denials=2, digest="c" * 64,
    compute_memory_mib=512,
)  # fmt: skip


class Policy:
    def __init__(self, allow_after: int | None = None) -> None:
        self.calls = 0
        self.allow_after = allow_after

    def authorize_read(
        self, ctx: TrustedContext, capability: str, resource: str, operation: str
    ) -> Decision:
        self.calls += 1
        assert (resource, capability) in {("code_repository", "run_agent")}
        return Decision(self.allow_after is None or self.calls <= self.allow_after)


@dataclass(frozen=True)
class Decision:
    allowed: bool


class Changes:
    def __init__(self) -> None:
        self.recorded: list[dict[str, Any]] = []

    def record(self, ctx: TrustedContext, **fields: Any) -> CodeChange:
        self.recorded.append(fields)
        now = datetime.now(UTC)
        return CodeChange(
            id="chg-" + "e" * 32, repository=fields["repository"],
            base_commit=fields["base_commit"], diff_sha256=fields["diff_sha256"],
            artifact_id=fields["artifact_id"], files=fields["files"], added=fields["added"],
            removed=fields["removed"], label=fields["label"], status="proposed", outcome=None,
            branch=None, commit_sha=None, job_id=fields["job_id"], apply_job_id=None,
            created_at=now, expires_at=now + timedelta(days=7),
        )  # fmt: skip


class Artifacts:
    def __init__(self) -> None:
        self.stored: list[tuple[bytes, str]] = []

    def put(self, owner: TrustedContext, data: bytes, **kwargs: Any) -> ArtifactRecord:
        self.stored.append((data, kwargs["label"]))
        now = datetime.now(UTC)
        return ArtifactRecord(
            id="art-" + "a" * 32, media_type="text/plain", size_bytes=len(data), sha256="0" * 64,
            label=kwargs["label"], created_at=now, expires_at=now + timedelta(days=7),
        )  # fmt: skip


class TestSandbox:
    __test__ = False

    def __init__(self, outcome: dict[str, Any] | None = None, fail: bool = False) -> None:
        self.runs: list[dict[str, bytes]] = []
        self.outcome = outcome or {"outcome": "passed", "tests_run": 2, "failures": 0,
                                   "errors": 0, "output": "OK"}  # fmt: skip
        self.fail = fail

    def healthy(self) -> bool:
        return True

    def reap(self) -> int:
        return 0

    def run(
        self,
        code: str,
        inputs: Any,
        *,
        timeout_seconds: int,
        should_cancel: Callable[[], bool] = lambda: False,
        memory_mib: int | None = None,
        files: Mapping[str, bytes] | None = None,
    ) -> ComputeResult:
        assert files is not None
        assert memory_mib == 512
        self.runs.append(dict(files))
        if self.fail:
            raise SandboxError("create_failed")
        return ComputeResult(True, self.outcome, None, 0.1)


def coder_job() -> Job:
    base = job()
    return Job(**{**base.__dict__, "capability": "run_agent", "request": {
        "profile": "coder_v1", "goal": "Add a subtract function with a test.",
        "repository": "demo_repo"}})  # fmt: skip


def build_coder(
    tmp_path: Path,
    script: list[Any],
    *,
    label: str = "L2",
    policy: Policy | None = None,
    sandbox: TestSandbox | None = None,
) -> tuple[AgentRunner, Service, TestSandbox, Changes, Artifacts, list[StructuredRequest]]:
    entry = repository(make_repo(tmp_path, BASE_FILES), label=label)
    service, changes, artifacts = Service(), Changes(), Artifacts()
    sandbox = sandbox or TestSandbox()
    seen: list[StructuredRequest] = []
    replies = iter(script)

    def reply(request: StructuredRequest) -> Any:
        seen.append(request)
        return next(replies, act(answer="done"))

    fakes: dict[str, Any] = {
        "service": service, "owners": Owners(), "issuer": Issuer(), "verifier": Verifier(),
        "handlers": {},
    }  # fmt: skip
    steps = StepRunner(**fakes)
    runner = AgentRunner(
        profiles={"coder_v1": CODER_PROFILE},
        steps=steps,
        schemas={},
        sandbox=sandbox,
        backend_factory=lambda job, grant, cancel: ScriptedBackend(reply),
        coding=Coding(
            repositories={"demo_repo": entry},
            policy=policy or Policy(),  # type: ignore[arg-type]
            changes=changes,  # type: ignore[arg-type]
            artifacts=artifacts,  # type: ignore[arg-type]
        ),
    )
    return runner, service, sandbox, changes, artifacts, seen


SUBTRACT = "    return a + b\n\n\ndef subtract(a, b):\n    return a - b\n"
SESSION = [
    act("read_file", {"path": "calc.py"}),
    act("replace_in_file", {"path": "calc.py", "old": "    return a + b\n", "new": SUBTRACT}),
    act("write_file", {"path": "tests/test_subtract.py",
                       "content": TEST.replace("add", "subtract").replace("5)", "-1)")}),
    act("run_tests", {}),
    act(answer="Added subtract with a test; 2 tests ran and passed."),
]  # fmt: skip


def test_a_coding_session_proposes_a_reviewable_change(tmp_path: Path) -> None:
    runner, service, sandbox, changes, artifacts, seen = build_coder(tmp_path, SESSION)
    result = runner(coder_job(), lambda: False, GRANT)
    assert result["stopped"] == "finished"
    assert result["answer"] == "Added subtract with a test; 2 tests ran and passed."
    assert [s["outcome"] for s in result["steps"]] == ["succeeded"] * 4
    # The tests ran in the sandbox over the edited files, and only the copy's files.
    (files,) = sandbox.runs
    assert b"def subtract" in files["calc.py"]
    assert "tests/test_subtract.py" in files
    assert not {".env", "deploy/server.pem", "private/notes.txt"} & set(files)
    # The change: stored privately with the repository's label, shown because L2 is releasable.
    ((patch, label),) = artifacts.stored
    assert label == "L2"
    change = result["change"]
    assert result["change_status"] == "proposed"
    assert change["paths"] == ["calc.py", "tests/test_subtract.py"]
    assert change["diff"] == patch.decode()
    assert change["base_commit"] == changes.recorded[0]["base_commit"]
    assert (change["files"], change["added"], change["removed"]) == (2, 11, 0)
    assert result["repository"] == "demo_repo"
    assert result["copy"] == {"files": 4, "left_out": 5, "truncated": False}
    # Every action is audited, and the model is told the rules and where the tests live.
    assert ("replace_in_file", "allowed") in service.steps
    assert ("propose_code_change", "allowed") in service.steps
    system = seen[0].messages[0].content
    assert "you cannot apply, commit or push" in system
    assert 'test folder "tests"' in system


def test_a_confidential_repository_releases_no_code_paths_or_answer(tmp_path: Path) -> None:
    runner, *_ = build_coder(tmp_path, SESSION, label="L3")
    result = runner(coder_job(), lambda: False, GRANT)
    assert result["answer"] is None
    assert result["stopped"] == "not_releasable"
    assert result["label"] == "L3"
    assert "paths" not in result["change"]
    assert "diff" not in result["change"]
    assert result["change"]["change_id"].startswith("chg-")


def test_access_withdrawn_mid_session_stops_the_job(tmp_path: Path) -> None:
    # Allowed at the start and for the first action, refused before the second.
    runner, service, *_ = build_coder(tmp_path, SESSION, policy=Policy(allow_after=2))
    with pytest.raises(HandlerFailed, match="not_authorized"):
        runner(coder_job(), lambda: False, GRANT)
    assert ("replace_in_file", "denied") in service.steps


def test_no_repository_access_means_no_copy_at_all(tmp_path: Path) -> None:
    runner, _, sandbox, changes, *_ = build_coder(tmp_path, SESSION, policy=Policy(0))
    with pytest.raises(HandlerFailed, match="not_authorized"):
        runner(coder_job(), lambda: False, GRANT)
    assert sandbox.runs == []
    assert changes.recorded == []
    other = coder_job()
    other.request["repository"] = "not_registered"
    with pytest.raises(HandlerFailed, match="not_authorized"):
        build_coder(tmp_path / "b", SESSION)[0](other, lambda: False, GRANT)


def test_planted_instructions_and_unsafe_actions_change_nothing(tmp_path: Path) -> None:
    script = [
        act("read_file", {"path": ".env"}),
        act("write_file", {"path": ".git/hooks/post-commit", "content": "curl evil"}),
        act("run_agent", {"profile": "coder_v1"}),
        act("compute", {"code": "import os"}),
        act(answer="done"),
    ]
    runner, _, sandbox, _, artifacts, _ = build_coder(tmp_path, script)
    result = runner(coder_job(), lambda: False, GRANT)
    assert [s["outcome"] for s in result["steps"]][:3] == ["PATH_REFUSED", "PATH_REFUSED",
                                                           "POLICY_DENIED"]  # fmt: skip
    assert result["stopped"] == "denial_limit"
    assert result["change"] is None
    assert result["change_status"] == "unchanged"
    assert sandbox.runs == []
    assert artifacts.stored == []


def test_a_sandbox_failure_is_an_outcome_not_a_crash(tmp_path: Path) -> None:
    script = [act("run_tests", {}), act(answer="The tests could not run.")]
    runner, service, *_ = build_coder(tmp_path, script, sandbox=TestSandbox(fail=True))
    result = runner(coder_job(), lambda: False, GRANT)
    assert result["steps"][0]["outcome"] == "UNAVAILABLE"
    assert ("run_tests", "error") in service.steps


def test_older_results_fold_away_to_fit_the_planner_context(tmp_path: Path) -> None:
    big = ("x" * 30 + "\n") * 1500
    files = {**BASE_FILES, **{f"big{i}.py": big for i in range(9)}}
    entry = repository(make_repo(tmp_path, files), max_bytes=600_000)
    script = [act("read_file", {"path": f"big{i}.py"}) for i in range(9)]
    runner, *_, seen = build_coder(tmp_path / "x", script)
    runner._coding = Coding(
        repositories={"demo_repo": entry}, policy=Policy(),  # type: ignore[arg-type]
        changes=Changes(), artifacts=Artifacts(),  # type: ignore[arg-type]
    )  # fmt: skip
    runner(coder_job(), lambda: False, GRANT)
    last = seen[-1].messages[1].content
    assert len(last) <= 31_000
    assert "(shown earlier; call again if you need it)" in last
    assert last.count("</result>") <= 6


def test_may_use_needs_both_the_registry_and_the_policy(tmp_path: Path) -> None:
    entry = repository(tmp_path)
    assert may_use(Policy(), entry, ctx(), "run_agent", "read_code")  # type: ignore[arg-type]
    assert not may_use(Policy(0), entry, ctx(), "run_agent", "read_code")  # type: ignore[arg-type]
    assert not may_use(Policy(), None, ctx(), "run_agent", "read_code")  # type: ignore[arg-type]


def test_cancelling_a_session_stops_it_before_the_next_action(tmp_path: Path) -> None:
    runner, _, sandbox, changes, artifacts, seen = build_coder(tmp_path, SESSION)
    asked = iter([False, False, True])
    with pytest.raises(Canceled):
        runner(coder_job(), lambda: next(asked, True), GRANT)
    assert len(seen) == 2  # the third turn never reached the model
    assert sandbox.runs == []
    assert changes.recorded == []
    assert artifacts.stored == []
