"""Running a workspace's tests (E3, ADR-0023): MCP-PEL's own code, run in the agent sandbox.

The model chooses nothing but a file-name pattern. The runner is fixed: Python's ``unittest``
discovery in the repository's test folder, in-process (no new program is started), with the
tests' own output captured and only its tail returned. Neither sandbox image installs packages,
so tests use the standard library; ``pytest`` style tests are not discovered.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from pel_core.agents.openshell import ComputeResult

RUNNER = """
import contextlib, io, os, sys, tempfile, unittest
here = os.getcwd()
os.makedirs(".pel-tmp", exist_ok=True)
tempfile.tempdir = os.path.join(here, ".pel-tmp")
sys.path.insert(0, here)
sys.dont_write_bytecode = True
buffer = io.StringIO()
outcome, counts = "error", (0, 0, 0)
with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
    try:
        suite = unittest.defaultTestLoader.discover(
            inputs["test_dir"], pattern=inputs["pattern"], top_level_dir=".")
        ran = unittest.TextTestRunner(stream=buffer, verbosity=1).run(suite)
        counts = (ran.testsRun, len(ran.failures), len(ran.errors))
        outcome = "passed" if ran.wasSuccessful() and ran.testsRun else (
            "no_tests" if not ran.testsRun else "failed")
    except BaseException as error:
        buffer.write("\\n" + type(error).__name__)
result = {"outcome": outcome, "tests_run": counts[0], "failures": counts[1],
          "errors": counts[2], "output": buffer.getvalue().replace(here, ".")[-4000:]}
"""
OUTCOMES = ("passed", "failed", "no_tests", "error", "timeout", "memory", "crashed")
_PATTERN = re.compile(r"^[A-Za-z0-9_*?.-]{1,40}$")


class WorkspaceSandbox(Protocol):
    def run(
        self,
        code: str,
        inputs: Any,
        *,
        timeout_seconds: int,
        should_cancel: Callable[[], bool] = ...,
        memory_mib: int | None = ...,
        files: Mapping[str, bytes] | None = ...,
    ) -> ComputeResult: ...


def chosen_pattern(arguments: Mapping[str, Any]) -> str | None:
    """The file-name pattern the model asked for (default ``test*.py``), or None if refused."""
    if set(arguments) - {"pattern"}:
        return None
    pattern = arguments.get("pattern", "test*.py")
    if not isinstance(pattern, str) or not _PATTERN.match(pattern) or not pattern.endswith(".py"):
        return None
    return pattern


def summarize(outcome: ComputeResult) -> dict[str, Any]:
    """The sandbox's answer, reduced to fixed fields; anything unexpected is ``crashed``."""
    if not outcome.ok:
        code = {"timeout": "timeout", "exit_137": "memory"}.get(outcome.error or "", "crashed")
        return {"outcome": code, "tests_run": 0, "failures": 0, "errors": 0, "output": ""}
    value = outcome.value
    if not isinstance(value, Mapping) or value.get("outcome") not in OUTCOMES:
        return {"outcome": "crashed", "tests_run": 0, "failures": 0, "errors": 0, "output": ""}
    numbers = {}
    for name in ("tests_run", "failures", "errors"):
        number = value.get(name)
        numbers[name] = number if isinstance(number, int) and 0 <= number < 10**6 else 0
    text = value.get("output")
    return {
        "outcome": value["outcome"],
        **numbers,
        "output": text[-4000:] if isinstance(text, str) else "",
    }
