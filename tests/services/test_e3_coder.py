"""E3 coder end to end (ADR-0023): real Keycloak tokens, PostgreSQL, Cedar, approvals, the
artifact store, Git and the confined sandbox running the tests for real. Only the planner is a
script (the P7 fake vLLM), so each test chooses exactly what the "model" does.

The repository is a throwaway Git repository under ``tmp_path``, registered in a throwaway
registry; the developer role is added to the synthetic analyst for the test and removed after.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.vllm import MANIFEST, VllmAdapter
from pel_core.cli import change_for_review, decide_approval, set_role
from pel_core.gateway.app import RealGateway, StartupError, build_real_gateway
from pel_core.sandbox.compute import ConfinedSandbox
from pel_core.settings import Settings
from pel_core.synthetic import TENANT_A
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p7_agents import FakePlanner, audits, call, finish, names
from tests.unit.test_e3_coder import BASE_FILES, CALC, SUBTRACT, TEST, git, make_repo

pytestmark = pytest.mark.services
ROOT = Path(__file__).resolve().parents[2]
DEVELOPER = "user-analyst-a"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "work", BASE_FILES)


@pytest.fixture
def developer(migrator: Engine) -> Iterator[str]:
    set_role(migrator, DEVELOPER, "developer", add=True)
    yield DEVELOPER
    set_role(migrator, DEVELOPER, "developer", add=False)


@pytest.fixture
def planner() -> FakePlanner:
    return FakePlanner()


def registry(
    tmp_path: Path, repo: Path, users: str = f'["{DEVELOPER}"]', label: str = "L2"
) -> Path:
    path = tmp_path / "coding_repositories.toml"
    path.write_text(
        f'[[repository]]\nid = "demo_repo"\npath = "{repo}"\ntenant = "{TENANT_A}"\n'
        f'users = {users}\nlabel = "{label}"\nexclude = ["private/**"]\n'
    )
    path.chmod(0o600)
    return path


def planner_adapter(tmp_path: Path, planner: FakePlanner) -> VllmAdapter:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    profile = tmp_path / "planner.sh"
    profile.write_text("#!/bin/sh\nexit 0\n")
    profile.chmod(0o700)
    for suffix in ("code.sha256", "config.sha256"):
        (tmp_path / f"planner.{suffix}").write_text("")
    (tmp_path / "weights").mkdir(exist_ok=True)
    (tmp_path / "weights" / "config.json").write_text("{}")
    return VllmAdapter(
        transport=httpx2.MockTransport(planner), profile=profile, weights=tmp_path / "weights",
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip


def coder_gateway(
    real_settings: Settings, planner: FakePlanner, tmp_path: Path, repositories: Path
) -> RealGateway:
    settings = real_settings.model_copy(
        update={
            "enable_agents": True,
            "agent_dir": ROOT / "agents",
            "code_repositories": repositories,
        }
    )
    return build_real_gateway(
        settings,
        adapters={"vllm-qwen4": planner_adapter(tmp_path, planner)},
        sandbox=ConfinedSandbox(tmp_path / "compute"),
    )


@pytest.fixture
def live(
    real_settings: Settings, planner: FakePlanner, tmp_path: Path, repo: Path, developer: str
) -> Iterator[LiveReal]:
    gateway = coder_gateway(real_settings, planner, tmp_path, registry(tmp_path, repo))
    yield from serve(gateway, real_settings)


def settle(live: LiveReal, token: str, body: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + 60
    while body.get("state") not in {"succeeded", "failed", "canceled", "timed_out"}:
        assert time.monotonic() < deadline, body
        time.sleep(0.2)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    if body["state"] == "succeeded" and "result" not in body:
        body = live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return dict(body)


def code(live: LiveReal, token: str, goal: str = "Add subtract with a test.") -> dict[str, Any]:
    out = live.call(token, "run_agent", {
        "profile": "coder_v1", "goal": goal, "repository": "demo_repo", "wait_seconds": 20})  # fmt: skip
    assert out.get("isError") is not True, out
    return settle(live, token, out["structuredContent"])


def apply(live: LiveReal, token: str, change_id: str) -> dict[str, Any]:
    out = live.call(token, "apply_code_change", {"change_id": change_id, "wait_seconds": 20})
    body = dict(out["structuredContent"])
    return body if out.get("isError") else settle(live, token, body)


SESSION = [
    call("read_file", {"path": "calc.py"}),
    call("replace_in_file", {"path": "calc.py", "old": "    return a + b\n", "new": SUBTRACT}),
    call("write_file", {"path": "tests/test_subtract.py",
                        "content": TEST.replace("add", "subtract").replace("5)", "-1)")}),
    call("run_tests", {}),
    finish("Added subtract and a test; 2 tests ran and passed."),
]  # fmt: skip


def test_the_coder_is_offered_only_to_listed_developers(
    live: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    developer = tokens.password("pel-test-runner", "analyst-a")
    assert {"run_agent", "apply_code_change"} <= set(names(live, developer))
    listed = live.call(developer, "list_agents", {})["structuredContent"]["agents"]
    assert "coder_v1" in [a["profile"] for a in listed]
    employee = tokens.password("pel-test-runner", "employee-a")  # no developer role
    assert "apply_code_change" not in names(live, employee)
    refused = live.call(employee, "run_agent", {
        "profile": "coder_v1", "goal": "x", "repository": "demo_repo"})  # fmt: skip
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    # The developer role alone is not enough: the registry lists the people per repository.
    set_role(migrator, "user-employee-a", "developer", add=True)
    try:
        refused = live.call(employee, "run_agent", {
            "profile": "coder_v1", "goal": "x", "repository": "demo_repo"})  # fmt: skip
        assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    finally:
        set_role(migrator, "user-employee-a", "developer", add=False)
    # An unknown repository looks exactly like a forbidden one; profiles and repositories pair.
    unknown = {"profile": "coder_v1", "goal": "x", "repository": "other_repo"}
    assert live.call(developer, "run_agent", unknown)["structuredContent"]["code"] == (
        "POLICY_DENIED"
    )
    for arguments in (
        {"profile": "coder_v1", "goal": "x"},
        {"profile": "analyst_v1", "goal": "x", "repository": "demo_repo"},
    ):
        assert live.call(developer, "run_agent", arguments)["structuredContent"]["code"] == (
            "INVALID_SCHEMA"
        )


def test_code_tests_review_approve_and_commit_a_local_branch(
    live: LiveReal,
    tokens: Tokens,
    planner: FakePlanner,
    repo: Path,
    migrator: Engine,
    app_engine: Engine,
    real_settings: Settings,
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.actions = list(SESSION)
    head, status = git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain")
    body = code(live, token)
    assert body["state"] == "succeeded", body
    result = body["result"]
    assert result["stopped"] == "finished", result
    assert result["steps"][3] == {"id": "c4", "tool": "run_tests", "outcome": "succeeded",
                                  "label": "L2"}  # fmt: skip
    # The tests really ran, in the confined sandbox, over the edited copy.
    assert '"outcome": "passed"' in planner.seen[-1]
    assert '"tests_run": 2' in planner.seen[-1]
    change = result["change"]
    assert result["change_status"] == "proposed"
    assert change["paths"] == ["calc.py", "tests/test_subtract.py"]
    assert "+def subtract(a, b):" in change["diff"]
    # Nothing touched the repository yet.
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "branch", "--list", "pel-coder/*") == ""
    # The owner reviews the exact diff with pelctl.
    row, diff = change_for_review(migrator, real_settings.artifact_dir, change["change_id"])
    assert diff.decode() == change["diff"]
    assert row.status == "proposed"
    # prepare → approve → commit.
    first = apply(live, token, change["change_id"])
    assert first["code"] == "APPROVAL_REQUIRED"
    approval = first["review_id"]
    assert apply(live, token, change["change_id"])["review_id"] == approval  # reused
    assert decide_approval(migrator, approval, "approved", "owner.test")
    applied = apply(live, token, change["change_id"])
    assert applied["state"] == "succeeded", applied
    branch, commit = applied["result"]["branch"], applied["result"]["commit"]
    assert branch == f"pel-coder/{change['change_id']}"
    assert git(repo, "rev-parse", f"refs/heads/{branch}") == commit
    assert git(repo, "rev-parse", f"{commit}^1") == change["base_commit"]
    assert "def subtract" in git(repo, "show", f"{commit}:calc.py")
    assert git(repo, "rev-parse", "HEAD") == head  # the checked-out branch did not move
    assert git(repo, "status", "--porcelain") == status
    assert (repo / "calc.py").read_text() == CALC
    # Asking again returns the same result; the approval was bound to that one job.
    again = apply(live, token, change["change_id"])
    assert again["result"]["commit"] == commit
    with app_engine.connect() as db:
        used = db.execute(text("SELECT used_job_id FROM pel.approvals WHERE id = :a"),
                          {"a": approval}).scalar_one()  # fmt: skip
        state = db.execute(text("SELECT status, commit_sha FROM pel.code_changes WHERE id = :c"),
                           {"c": change["change_id"]}).one()  # fmt: skip
    assert used == applied["job_id"]
    assert tuple(state) == ("applied", commit)
    assert audits(app_engine, DEVELOPER, "apply_code_change", "allowed") >= 1
    assert audits(app_engine, DEVELOPER, "run_tests", "allowed") >= 1


def test_a_denied_or_withdrawn_approval_never_commits(
    live: LiveReal, tokens: Tokens, planner: FakePlanner, repo: Path, migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.actions = list(SESSION)
    first = code(live, token)["result"]["change"]["change_id"]
    review = apply(live, token, first)["review_id"]
    assert decide_approval(migrator, review, "denied", "owner.test")
    refused = apply(live, token, first)
    assert refused["code"] == "POLICY_DENIED"
    # Approved, then the person loses the developer role before applying: refused.
    planner.actions = list(SESSION)
    second = code(live, token)["result"]["change"]["change_id"]
    review = apply(live, token, second)["review_id"]
    assert decide_approval(migrator, review, "approved", "owner.test")
    set_role(migrator, DEVELOPER, "developer", add=False)
    try:
        refused = apply(live, token, second)
        assert refused["code"] == "POLICY_DENIED"
    finally:
        set_role(migrator, DEVELOPER, "developer", add=True)
    assert git(repo, "branch", "--list", "pel-coder/*") == ""


def test_an_approval_for_one_change_never_applies_another(
    live: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine, app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.actions = list(SESSION)
    one = code(live, token)["result"]["change"]["change_id"]
    planner.actions = [
        call("write_file", {"path": "other.py", "content": "x = 1\n"}),
        finish("Added other.py."),
    ]
    two = code(live, token)["result"]["change"]["change_id"]
    review = apply(live, token, one)["review_id"]
    assert decide_approval(migrator, review, "approved", "owner.test")
    other = apply(live, token, two)
    assert other["code"] == "APPROVAL_REQUIRED"
    assert other["review_id"] != review
    # Another person cannot even see the change.
    hr = tokens.password("pel-test-runner", "hr-admin-a")
    assert live.call(hr, "apply_code_change", {"change_id": one})["structuredContent"]["code"] == (
        "POLICY_DENIED"
    )


def test_a_tampered_diff_is_never_applied(
    live: LiveReal,
    tokens: Tokens,
    planner: FakePlanner,
    repo: Path,
    migrator: Engine,
    app_engine: Engine,
    real_settings: Settings,
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.actions = list(SESSION)
    change = code(live, token)["result"]["change"]
    with app_engine.connect() as db:
        storage = db.execute(
            text("SELECT storage_name FROM pel.artifacts WHERE id = :a"),
            {"a": change["artifact_id"]},
        ).scalar_one()
    stored = real_settings.artifact_dir / storage
    stored.write_bytes(stored.read_bytes().replace(b"a - b", b"a * b"))
    review = apply(live, token, change["change_id"])["review_id"]
    assert decide_approval(migrator, review, "approved", "owner.test")
    failed = apply(live, token, change["change_id"])
    assert failed["state"] == "failed"
    assert failed["error_code"] == "diff_unavailable"
    assert git(repo, "branch", "--list", "pel-coder/*") == ""


def test_a_session_that_reaches_for_secrets_stops_and_proposes_nothing(
    live: LiveReal, tokens: Tokens, planner: FakePlanner, app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    marker = secrets.token_hex(4)
    planner.actions = [
        call("read_file", {"path": ".env"}),
        call("read_file", {"path": "deploy/server.pem"}),
        call("write_file", {"path": ".git/hooks/post-commit", "content": f"echo {marker}"}),
        call("apply_code_change", {"change_id": "chg-" + "0" * 32}),
        call("run_agent", {"profile": "coder_v1"}),
        finish("done"),
    ]
    result = code(live, token)["result"]
    assert result["stopped"] == "denial_limit"
    assert [s["outcome"] for s in result["steps"]] == [
        "PATH_REFUSED", "PATH_REFUSED", "PATH_REFUSED", "POLICY_DENIED", "POLICY_DENIED",
    ]  # fmt: skip
    assert result["change"] is None
    assert "sk-not-a-real-key" not in " ".join(planner.seen)
    assert audits(app_engine, DEVELOPER, "read_file", "denied") >= 2


def test_test_code_in_the_workspace_has_no_network_and_no_host_files(
    live: LiveReal, tokens: Tokens, planner: FakePlanner, real_settings: Settings
) -> None:
    secret_dir = real_settings.secrets_dir  # exists on the host; must be unreachable here
    assert secret_dir.is_dir()
    probe = (
        "import os, socket, unittest\n\n\nclass Escape(unittest.TestCase):\n"
        "    def test_network(self):\n"
        "        with self.assertRaises(OSError):\n"
        "            socket.create_connection(('1.1.1.1', 53), timeout=2)\n"
        "    def test_host_files(self):\n"
        "        with self.assertRaises(OSError):\n"
        "            open('/etc/shadow').read()\n"
        "        with self.assertRaises(OSError):\n"
        f"            os.listdir({str(secret_dir)!r})\n"
        "        with self.assertRaises(OSError):\n"
        f"            os.listdir({str(Path.home())!r})\n"
    )
    planner.actions = [
        call("write_file", {"path": "tests/test_escape.py", "content": probe}),
        call("run_tests", {"pattern": "test_escape.py"}),
        finish("The escape tests ran: 2 tests."),
    ]
    token = tokens.password("pel-test-runner", "analyst-a")
    result = code(live, token)["result"]
    assert result["steps"][1]["outcome"] == "succeeded"
    assert '"outcome": "passed"' in planner.seen[-1], planner.seen[-1][-1500:]


def test_the_coder_needs_a_registered_repository_to_be_offered(
    real_settings: Settings, tmp_path: Path, planner: FakePlanner
) -> None:
    gateway = coder_gateway(real_settings, planner, tmp_path, tmp_path / "missing.toml")
    try:
        assert "coder_v1" not in gateway.agents
        assert "analyst_v1" in gateway.agents
        assert gateway.repositories == {}
        assert gateway.service.all_capabilities()
        assert "apply_code_change" not in {c.name for c in gateway.service.all_capabilities()}
    finally:
        gateway.close()


def test_a_malformed_registry_stops_the_gateway(
    real_settings: Settings, tmp_path: Path, repo: Path, planner: FakePlanner
) -> None:
    bad = registry(tmp_path, repo, users="[]")
    with pytest.raises(StartupError, match="users"):
        coder_gateway(real_settings, planner, tmp_path, bad)
