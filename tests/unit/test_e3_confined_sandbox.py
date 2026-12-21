"""E3: the boundary suite against MCP-PEL's own confined backend, on this machine (ADR-0022).

Needs Linux aarch64 with Landlock; elsewhere it is skipped (the backend refuses to run there).
The same suite runs against OpenShell on the device: tests/spark/test_e3_boundary_device.py.
"""

from __future__ import annotations

import platform
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.sandbox_boundary import SUITE, Backend

from pel_core.agents.openshell import SandboxCanceled, SandboxError
from pel_core.sandbox.compute import ConfinedSandbox
from pel_core.sandbox.confine import landlock_abi

pytestmark = pytest.mark.skipif(
    platform.machine() != "aarch64" or platform.system() != "Linux" or landlock_abi() < 6,
    reason="confinement is implemented for Linux aarch64 with Landlock ABI >= 6",
)


@pytest.fixture(scope="module")
def backend(tmp_path_factory: pytest.TempPathFactory) -> Backend:
    root = tmp_path_factory.mktemp("compute")
    return Backend("confined", ConfinedSandbox(root), scratch=".")


@pytest.mark.parametrize("check", SUITE, ids=lambda c: c.__name__)
def test_the_boundary(backend: Backend, check: Callable[[Backend], None]) -> None:
    check(backend)


def test_no_result_and_oversized_inputs(backend: Backend) -> None:
    assert backend.box.run("x = 1", {}, timeout_seconds=10).error == "no_result"
    with pytest.raises(SandboxError, match="too_large"):
        backend.box.run("result = 1", {"v": "x" * 70_000}, timeout_seconds=10)


def test_cancellation_kills_the_computation(backend: Backend) -> None:
    calls = [0]

    def cancel_soon() -> bool:
        calls[0] += 1
        return calls[0] > 50  # about half a second in

    with pytest.raises(SandboxCanceled):
        backend.box.run("import time\ntime.sleep(60)\nresult = 1", {}, timeout_seconds=30,
                        should_cancel=cancel_soon)  # fmt: skip
    assert backend.box.reap() == 0


def test_without_a_scope_the_caps_still_hold(tmp_path: Path) -> None:
    unscoped = Backend("confined-no-scope", ConfinedSandbox(tmp_path, cgroup=False), scratch=".")
    for check in SUITE:
        if check.__name__ in ("holds_the_process_cap", "holds_the_memory_cap",
                              "has_no_network_route"):  # fmt: skip
            check(unscoped)


def test_a_confinement_failure_never_runs_the_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """If any confinement layer fails, the process reports it and reads nothing, runs nothing."""
    import pel_core.sandbox.compute as compute
    from pel_core.sandbox.confine import ConfinementError

    def refuse(**_: object) -> None:
        raise ConfinementError("landlock unavailable")

    (tmp_path / "code.py").write_text("open('ran', 'w').write('x')\nresult = 1")
    (tmp_path / "input.json").write_text("{}")
    monkeypatch.setattr(compute, "confine", refuse)
    status = compute.main(["--workdir", str(tmp_path), "--memory-mib", "64", "--cpu-seconds", "5"])
    assert status == 3
    assert '"confinement_failed"' in capsys.readouterr().out
    assert not (tmp_path / "ran").exists()


def test_a_process_that_ends_without_output_is_never_a_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agent step fails rather than appearing to have run."""
    import sys

    box = ConfinedSandbox(tmp_path, cgroup=False)
    monkeypatch.setattr(sys, "executable", "/usr/bin/false")  # ends at once, prints nothing
    result = box.run("result = 1", {}, timeout_seconds=10)
    assert (result.ok, result.error) == (False, "exit_1")
