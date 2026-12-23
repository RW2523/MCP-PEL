"""Final stabilization on this GB10: the kernel enforces the confined steps' budgets.

- Memory: a step that tries to use more than its cap is stopped (cgroup MemoryMax or RLIMIT_AS),
  and nothing of it is left running.
- CPU: a step that spins gets at most its cgroup CPUQuota of CPU time.
- Many steps at once each keep their own caps and all clean up.
Opt-in (``-m spark``); needs systemd user scopes (checked).
"""

from __future__ import annotations

import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from pel_core.sandbox.runner import SandboxFailed, run_confined
from pel_core.sandbox.scope import user_scopes_available

pytestmark = pytest.mark.spark


@pytest.fixture(autouse=True)
def scopes() -> None:
    if not user_scopes_available():
        pytest.skip("no systemd user scopes on this machine")


def step(
    tmp_path: Path, load: str, memory_mib: int = 512, quota: int | None = None
) -> dict[str, Any]:
    return run_confined(
        ["pel_core.sandbox.adapter_executor", "--app", "ollama", "--probe", "--probe-load", load],
        {}, work_root=tmp_path, memory_mib=memory_mib, cpu_seconds=60, max_tasks=32, cgroup=True,
        timeout_seconds=60, should_cancel=lambda: False, cpu_quota_percent=quota,
    )  # fmt: skip


def leftovers() -> list[str]:
    argv = ["/usr/bin/pgrep", "-f", "pel_core.sandbox.adapter_executor"]
    return subprocess.run(argv, capture_output=True, text=True, check=False).stdout.split()  # noqa: S603


def test_a_step_over_its_memory_cap_is_stopped_and_leaves_nothing(tmp_path: Path) -> None:
    assert step(tmp_path, "memory:200", memory_mib=1024)["allocated_mib"] == 200
    with pytest.raises(SandboxFailed):
        step(tmp_path, "memory:1500", memory_mib=1024)
    assert leftovers() == []
    assert list(tmp_path.iterdir()) == []  # work directories removed


def test_a_spinning_step_gets_no_more_than_its_cpu_quota(tmp_path: Path) -> None:
    out = step(tmp_path, "cpu:3", memory_mib=1024, quota=50)
    print(f"\nwall {out['wall_seconds']} s, cpu {out['cpu_seconds']} s at CPUQuota=50%")
    assert out["cpu_seconds"] <= 0.5 * out["wall_seconds"] + 0.5
    full = step(tmp_path, "cpu:2", memory_mib=1024, quota=None)
    assert full["cpu_seconds"] >= 0.8 * full["wall_seconds"]  # without a quota it gets a core


def test_many_steps_at_once_keep_their_caps_and_clean_up(tmp_path: Path) -> None:
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: step(tmp_path, "memory:100", memory_mib=512), range(16)))
    print(f"\n16 confined steps, 8 at a time, in {time.monotonic() - started:.1f} s")
    assert all(r["allocated_mib"] == 100 for r in results)
    assert leftovers() == []
    assert list(tmp_path.iterdir()) == []
