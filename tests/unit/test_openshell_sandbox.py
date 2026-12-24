"""P7 OpenShell sandbox adapter with a fake CLI: what reaches the command line, and cleanup.

The device checks (network refused, no credentials, Landlock, process and memory caps) are in
tests/spark/test_p7_openshell_device.py.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from pel_core.agents.openshell import (
    BOOTSTRAP,
    MAX_CODE_BYTES,
    MAX_OUTPUT_BYTES,
    OpenShellConfig,
    OpenShellSandbox,
    SandboxCanceled,
    SandboxError,
    policy_digest,
)

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "deploy/openshell/agent-compute-policy.yaml"
HOSTILE_CODE = "result = 6 * 7  # '; rm -rf ~ ; $(curl evil) `id`"
PRIVATE_INPUT = {"excerpt": "private text that must stay out of argv"}


class FakeCli:
    def __init__(self, exec_result: tuple[int, str] = (0, '{"result": 42}\n'),
                 fail: str | None = None) -> None:  # fmt: skip
        self.calls: list[list[str]] = []
        self.kwargs: list[dict[str, Any]] = []
        self.uploaded: dict[str, bytes] = {}
        self.exec_result, self.fail = exec_result, fail

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        self.kwargs.append(kwargs)
        verb = argv[1:3]
        if verb == ["sandbox", "upload"]:
            self.uploaded[argv[5]] = Path(argv[4]).read_bytes()
        if verb == ["sandbox", "exec"]:
            if self.fail == "exec_timeout":
                raise subprocess.TimeoutExpired(argv, 1)
            code, out = self.exec_result
            return subprocess.CompletedProcess(argv, code, out, "")
        if verb == ["sandbox", "create"] and self.fail == "create":
            return subprocess.CompletedProcess(argv, 1, "", "error")
        if verb == ["sandbox", "list"]:
            listing = "NAME CREATED PHASE\npel-agent-0011aabb x Ready\nsomeone-else x Ready\n"
            return subprocess.CompletedProcess(argv, 0, listing, "")
        return subprocess.CompletedProcess(argv, 0, "", "")


class FinishedProcess:
    """``sandbox exec`` as a started process that has already finished with the fake's answer."""

    def __init__(self, cli: FakeCli, argv: list[str], **kwargs: Any) -> None:
        self.args, self.killed = argv, False
        try:
            self.done: subprocess.CompletedProcess[str] | None = cli(argv, **kwargs)
        except subprocess.TimeoutExpired:  # a client that never answers
            self.done = None
        self.returncode = self.done.returncode if self.done else -9

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        if self.done is None:
            if self.killed:
                return "", ""
            raise subprocess.TimeoutExpired(self.args, timeout or 0)
        return self.done.stdout, self.done.stderr

    def kill(self) -> None:
        self.killed = True


def sandbox(cli: FakeCli, policy: Path = POLICY, starter: Any = None) -> OpenShellSandbox:
    config = OpenShellConfig(
        binary=Path("/opt/openshell"), cli_config_home=Path("/cfg"), policy=policy,
        policy_sha256=policy_digest(POLICY),
    )  # fmt: skip
    started: Any = starter or (lambda argv, **kw: FinishedProcess(cli, argv, **kw))
    return OpenShellSandbox(config, runner=cli, starter=started)


def test_code_and_inputs_travel_as_files_never_on_a_command_line() -> None:
    cli = FakeCli()
    result = sandbox(cli).run(HOSTILE_CODE, PRIVATE_INPUT, timeout_seconds=20)
    assert result.ok
    assert result.value == 42
    flat = " ".join(" ".join(argv) for argv in cli.calls)
    assert "rm -rf" not in flat
    assert "private text" not in flat
    assert cli.uploaded["/sandbox/in/code.py"] == HOSTILE_CODE.encode()
    assert b"private text" in cli.uploaded["/sandbox/in/input.json"]
    assert cli.uploaded["/sandbox/in/main.py"] == BOOTSTRAP.encode()
    for kwargs in cli.kwargs:
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert "shell" not in kwargs
        assert set(kwargs["env"]) == {"PATH", "HOME", "XDG_CONFIG_HOME",
                                      "OPENSHELL_GATEWAY_ENDPOINT", "NO_COLOR"}  # fmt: skip
        assert kwargs["env"]["OPENSHELL_GATEWAY_ENDPOINT"] == "https://127.0.0.1:17670"
    create = next(a for a in cli.calls if a[1:3] == ["sandbox", "create"])
    assert create[create.index("--policy") + 1] == str(POLICY)
    assert "--no-auto-providers" in create
    assert create[create.index("--memory") + 1] == "256Mi"
    run = next(a for a in cli.calls if a[1:3] == ["sandbox", "exec"])
    assert run[-3:] == ["python3", "-I", "/sandbox/in/main.py"]


@pytest.mark.parametrize("fail", ["create", "exec_timeout"])
def test_the_sandbox_is_always_deleted(fail: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    ticks = iter(range(0, 10_000, 50))  # each reading of the clock is 50 s later
    monkeypatch.setattr(time, "monotonic", lambda: float(next(ticks)))
    cli = FakeCli(fail=fail)
    box = sandbox(cli)
    if fail == "create":
        with pytest.raises(SandboxError):
            box.run("result = 1", {}, timeout_seconds=5)
    else:
        assert box.run("result = 1", {}, timeout_seconds=5).error == "timeout"
    created = next(a for a in cli.calls if a[1:3] == ["sandbox", "create"])
    name = created[created.index("--name") + 1]
    assert cli.calls[-1] == ["/opt/openshell", "sandbox", "delete", name]
    assert len(name) <= 19


def test_a_changed_policy_file_is_refused(tmp_path: Path) -> None:
    edited = tmp_path / "policy.yaml"
    edited.write_text(POLICY.read_text() + "network_policies: {}\n")
    cli = FakeCli()
    with pytest.raises(SandboxError, match="policy_changed"):
        sandbox(cli, edited).run("result = 1", {}, timeout_seconds=5)
    assert cli.calls == []


def test_the_reviewed_policy_has_no_network_rules_and_requires_landlock() -> None:
    text = POLICY.read_text()
    assert "network_policies" not in text
    assert "compatibility: hard_requirement" in text
    assert 'run_as_user: "1500"' in text


def test_oversized_code_or_inputs_are_refused_before_anything_starts() -> None:
    cli = FakeCli()
    with pytest.raises(SandboxError, match="too_large"):
        sandbox(cli).run("x" * (MAX_CODE_BYTES + 1), {}, timeout_seconds=5)
    with pytest.raises(SandboxError, match="too_large"):
        sandbox(cli).run("result = 1", {"v": "x" * 70_000}, timeout_seconds=5)
    assert cli.calls == []


def test_cancellation_before_start_runs_nothing() -> None:
    cli = FakeCli()
    with pytest.raises(SandboxCanceled):
        sandbox(cli).run("result = 1", {}, timeout_seconds=5, should_cancel=lambda: True)
    assert cli.calls == []


@pytest.mark.parametrize(
    ("returned", "error"),
    [
        ((124, ""), "timeout"),
        ((137, ""), "exit_137"),
        ((4, '{"error": "no_result"}\n'), "no_result"),
        ((0, "not json\n"), "bad_output"),
        ((0, '{"result": 1, "extra": 2}\n'), "bad_output"),
        ((0, '{"result": "' + "x" * MAX_OUTPUT_BYTES + '"}\n'), "too_large"),
    ],
)
def test_outputs_other_than_one_result_are_failures(returned: tuple[int, str], error: str) -> None:
    result = sandbox(FakeCli(exec_result=returned)).run("result = 1", {}, timeout_seconds=5)
    assert not result.ok
    assert result.error == error


def test_reap_deletes_only_mcp_pel_sandboxes() -> None:
    cli = FakeCli()
    assert sandbox(cli).reap() == 1
    deletes = [a for a in cli.calls if a[1:3] == ["sandbox", "delete"]]
    assert deletes == [["/opt/openshell", "sandbox", "delete", "pel-agent-0011aabb"]]


def test_a_running_computation_stops_when_cancelled() -> None:
    """Remediation R6: ``sandbox exec`` blocked until the compute timeout, so a cancel waited up
    to minutes. Now the client is stopped at once and the sandbox is deleted."""
    import sys
    import time

    cli = FakeCli()
    running: list[subprocess.Popen[str]] = []

    def long_exec(argv: list[str], **kwargs: Any) -> subprocess.Popen[str]:
        cli.calls.append(argv)
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        running.append(process)
        return process

    started = time.monotonic()
    with pytest.raises(SandboxCanceled):
        sandbox(cli, starter=long_exec).run(
            "result = 1", {}, timeout_seconds=300,
            should_cancel=lambda: time.monotonic() - started > 1,
        )  # fmt: skip
    assert time.monotonic() - started < 10  # not the 300 s compute timeout
    assert running[0].poll() is not None  # the client was stopped
    verbs = [c[1:3] for c in cli.calls]
    assert verbs[-1] == ["sandbox", "delete"]  # and the sandbox (the computation) removed
