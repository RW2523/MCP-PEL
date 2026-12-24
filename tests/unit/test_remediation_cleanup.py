"""Remediation R5, offline: confined steps do not outlive the gateway, and a gateway that takes
control cleans up what a crashed one left (processes and scratch folders; reservations are in
``tests/services/test_remediation_recovery.py``)."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from pel_core.sandbox.cleanup import STEP_MODULES, end_leftover_steps, remove_leftover_folders
from pel_core.sandbox.runner import CONFINED_MODULES

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="uses /proc and prctl")


def gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().split(")")[-1].split()[0]
        except OSError:
            return True
        if state == "Z":  # dead, waiting for its (gone) parent's reaper
            return True
        time.sleep(0.05)
    return False


def test_a_step_dies_when_the_process_that_started_it_ends() -> None:
    step = (
        "import os, time\n"
        "from pel_core.sandbox.parent import die_with_parent\n"
        "assert die_with_parent(os.getppid())\n"
        "print('ready', flush=True)\n"
        "time.sleep(60)\n"
    )
    middle = (
        "import subprocess, sys, time\n"
        f"p = subprocess.Popen([sys.executable, '-c', {step!r}], stdout=subprocess.PIPE)\n"
        "assert p.stdout.readline().strip() == b'ready'\n"
        "print(p.pid, flush=True)\n"
    )  # the middle process (a stand-in gateway) exits right after its step is ready
    environment = {**os.environ, "PYTHONPATH": "src"}
    out = subprocess.run([sys.executable, "-c", middle], capture_output=True, text=True,  # noqa: S603 - fixed argv, our own test code
                         timeout=30, check=True, env=environment)  # fmt: skip
    assert gone(int(out.stdout.strip()))


def test_a_step_whose_gateway_is_already_gone_does_not_run() -> None:
    """Checked in a child: the death signal must not be set on the test runner itself."""
    code = (
        "from pel_core.sandbox.parent import die_with_parent\n"
        "assert die_with_parent(None)\n"  # not asked: a direct run
        "assert not die_with_parent(1)\n"  # "started by" a process that is not its parent
    )
    environment = {**os.environ, "PYTHONPATH": "src"}
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30, env=environment)  # noqa: S603 - fixed argv, our own test code


def test_leftover_step_processes_are_ended_and_nothing_else() -> None:
    fake_step = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", "-m", "pel_core.sandbox.executor"]
    )
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        time.sleep(0.2)
        assert end_leftover_steps() >= 1
        assert fake_step.wait(timeout=5) == -9
        assert bystander.poll() is None  # not a step: left alone
    finally:
        for process in (fake_step, bystander):
            if process.poll() is None:
                process.kill()
                process.wait()


def test_only_scratch_folders_are_removed(tmp_path: Path) -> None:
    for name in ("job-abc", "compute-def", "keep-me"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "file").write_text("x")
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (tmp_path / "job-link").symlink_to(outside, target_is_directory=True)
    assert remove_leftover_folders([tmp_path, tmp_path / "missing"]) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["job-link", "keep-me"]
    assert outside.is_dir()  # a link is never followed


def test_every_confined_module_is_known_to_the_cleanup() -> None:
    assert set(CONFINED_MODULES) <= set(STEP_MODULES)
    assert "pel_core.sandbox.compute" in STEP_MODULES


def test_worker_ids_name_one_gateway_process() -> None:
    """R5: with fixed worker ids, a gateway still shutting down and its successor fenced leases
    as the same worker (the browser suite caught a session job lost this way)."""
    from pel_core.gateway.app import process_worker_id

    first, second = process_worker_id("gateway-worker-1"), process_worker_id("gateway-worker-1")
    assert first != second
    assert first.startswith(f"gateway-worker-1-{os.getpid()}-")
    code = "from pel_core.gateway.app import process_worker_id; print(process_worker_id('w'))"
    environment = {**os.environ, "PYTHONPATH": "src"}
    other = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,  # noqa: S603 - fixed argv
                           check=True, env=environment).stdout.strip()  # fmt: skip
    assert not other.startswith(f"w-{os.getpid()}-")
