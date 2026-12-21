"""What an agent's computation can send back is bounded inside the sandbox (R53).

The gateway read the sandbox's whole stdout into memory before checking its size, so code that
printed without end could fill the gateway's memory. The bootstrap now runs the code in a child
whose own output goes nowhere; only its JSON result travels back, read to at most the limit.
These run the real bootstrap locally with the sandbox paths pointed at a temporary folder.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from pel_core.agents.openshell import BOOTSTRAP, MAX_OUTPUT_BYTES


def run(tmp_path: Path, code: str, inputs: object = None) -> subprocess.CompletedProcess[bytes]:
    (tmp_path / "input.json").write_text(json.dumps(inputs or {}))
    (tmp_path / "code.py").write_text(code)
    script = tmp_path / "main.py"
    script.write_text(BOOTSTRAP.replace("/sandbox/in", str(tmp_path)))
    return subprocess.run(  # noqa: S603 - this interpreter and a script we wrote
        [sys.executable, "-I", str(script)], capture_output=True, timeout=60, check=False
    )


def test_a_result_comes_back(tmp_path: Path) -> None:
    ran = run(tmp_path, "result = inputs['v'] / 2", {"v": 128907})
    assert ran.returncode == 0
    assert json.loads(ran.stdout.splitlines()[-1]) == {"result": 64453.5}


def test_printing_without_end_reaches_nobody(tmp_path: Path) -> None:
    ran = run(tmp_path, "for _ in range(200_000):\n    print('x' * 1000)\nresult = 1")
    assert ran.returncode == 0
    assert len(ran.stdout) < 100  # 200 MB printed; only the result line came out
    assert json.loads(ran.stdout) == {"result": 1}
    assert ran.stderr == b""


@pytest.mark.parametrize(
    ("code", "status"),
    [("x = 1", 4), ("raise ValueError('boom')", 1), ("import sys\nsys.exit(7)", 1)],
)
def test_no_result_and_errors_keep_their_codes(tmp_path: Path, code: str, status: int) -> None:
    ran = run(tmp_path, code)
    assert ran.returncode == status
    assert len(ran.stdout) <= MAX_OUTPUT_BYTES + 1


def test_an_oversized_result_is_cut_at_the_limit(tmp_path: Path) -> None:
    ran = run(tmp_path, "result = 'y' * 10_000_000")
    assert len(ran.stdout) <= MAX_OUTPUT_BYTES + 2  # the gateway then reports too_large
    assert len(ran.stdout) > MAX_OUTPUT_BYTES


def test_a_killed_computation_reports_128_plus_the_signal(tmp_path: Path) -> None:
    """Found on the GB10: the kernel kills the child at the memory cap, and the bootstrap must
    report it as a shell would (137 for SIGKILL), not as a plain error."""
    ran = run(tmp_path, "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)")
    assert ran.returncode == 137
