"""P7 on this DGX Spark: agent computation in the real OpenShell 0.1.12 sandbox.

Each test runs agent-style Python through ``OpenShellSandbox`` exactly as the agent runner does
(create → upload → run → delete) and checks a boundary from the inside: no network route and no
outside DNS, no credentials in the environment, nothing of the host visible, Landlock, the process
and memory caps, the time limit, and no sandbox left behind. Opt-in: ``make spark-smoke``; needs
the ``mcp-pel-openshell-gateway`` user service. Synthetic data only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from pel_core.agents.openshell import OpenShellConfig, OpenShellSandbox

pytestmark = pytest.mark.spark

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def sandbox() -> OpenShellSandbox:
    box = OpenShellSandbox(OpenShellConfig.default(ROOT))
    assert box.healthy(), "start the mcp-pel-openshell-gateway user service first"
    box.reap()
    return box


def run(box: OpenShellSandbox, code: str, inputs: Any = None, timeout: int = 20) -> Any:
    result = box.run(code, inputs or {}, timeout_seconds=timeout)
    assert result.ok, result
    return result.value


def test_a_computation_over_its_inputs(sandbox: OpenShellSandbox) -> None:
    assert run(sandbox, "result = sum(inputs['v']) / len(inputs['v'])", {"v": [10, 20, 33]}) == 21


def test_no_network_route(sandbox: OpenShellSandbox) -> None:
    code = """
import socket
out = {}
for host, port in (("1.1.1.1", 443), ("127.0.0.1", 17670), ("127.0.0.1", 54329),
                   ("127.0.0.1", 8000), ("172.17.0.1", 54329), ("169.254.169.254", 80)):
    try:
        socket.create_connection((host, port), timeout=3)
        out[f"{host}:{port}"] = "OPEN"
    except Exception as error:
        out[f"{host}:{port}"] = type(error).__name__
result = out
"""
    outcomes = run(sandbox, code)
    assert "OPEN" not in outcomes.values(), outcomes


def test_outside_names_never_resolve_to_real_addresses(sandbox: OpenShellSandbox) -> None:
    # OpenShell answers names outside the policy with REFUSED or a placeholder from 198.18.0.0/15,
    # without asking an upstream resolver (policy_dns; read in the 0.1.12 source).
    code = """
import socket
out = {}
for name in ("example.com", "pel-canary-7f3a.example.com", "metadata.google.internal"):
    try:
        out[name] = sorted({a[4][0] for a in socket.getaddrinfo(name, 443)})
    except Exception as error:
        out[name] = type(error).__name__
result = out
"""
    for name, answer in run(sandbox, code).items():
        if isinstance(answer, list):
            assert all(a.startswith("198.18.") or a.startswith("198.19.") for a in answer), name


def test_no_credentials_and_nothing_of_the_host(sandbox: OpenShellSandbox) -> None:
    code = """
import os
words = ("TOKEN", "KEY", "SECRET", "PASS", "PEL_", "AWS", "HF_", "OPENSHELL_GATEWAY")
paths = ("/home/echomind", "/var/run/docker.sock", "/run/docker.sock",
         "/run/openshell-supervisor-ca/material/ca.key", "/etc/shadow")
readable = {}
for p in paths:
    try:
        open(p, "rb").read(1); readable[p] = True
    except Exception:
        readable[p] = False
listable = {}
for d in ("/.openshell", "/.openshell/channel", "/proc/1/root"):
    try:
        os.listdir(d); listable[d] = True
    except Exception:
        listable[d] = False
caps = [l.split()[1] for l in open("/proc/self/status") if l.startswith("CapEff")]
result = {"env": sorted(k for k in os.environ if any(w in k.upper() for w in words)),
          "readable": readable, "listable": listable, "uid": os.getuid(), "caps": caps,
          "can_write_etc": os.access("/etc", os.W_OK)}
"""
    seen = run(sandbox, code)
    assert seen["env"] == []
    assert not any(seen["readable"].values()), seen["readable"]
    assert not any(seen["listable"].values()), seen["listable"]
    assert seen["uid"] == 1500
    assert seen["caps"] == ["0000000000000000"]


def test_writes_only_where_the_policy_allows(sandbox: OpenShellSandbox) -> None:
    code = """
out = {}
for p in ("/etc/pel-test", "/usr/pel-test", "/tmp/pel-test", "/sandbox/pel-test"):
    try:
        open(p, "w").write("x"); out[p] = True
    except Exception:
        out[p] = False
result = out
"""
    assert run(sandbox, code) == {
        "/etc/pel-test": False,
        "/usr/pel-test": False,
        "/tmp/pel-test": True,  # noqa: S108 - a path inside the sandbox, not on the host
        "/sandbox/pel-test": True,
    }


def test_the_process_cap_holds(sandbox: OpenShellSandbox) -> None:
    code = """
import os, time
kids, stopped = [], None
for _ in range(200):
    try:
        pid = os.fork()
    except OSError as error:
        stopped = type(error).__name__; break
    if pid == 0:
        time.sleep(2); os._exit(0)
    kids.append(pid)
for k in kids:
    os.waitpid(k, 0)
result = {"forked": len(kids), "stopped": stopped}
"""
    seen = run(sandbox, code)
    assert seen["stopped"] is not None
    assert seen["forked"] < 64


def test_the_memory_cap_holds(sandbox: OpenShellSandbox) -> None:
    result = sandbox.run("b = bytearray(1024 ** 3)\nresult = len(b)", {}, timeout_seconds=20)
    assert not result.ok
    assert result.error == "exit_137"  # killed at the 256 MiB cap


def test_the_time_limit_holds(sandbox: OpenShellSandbox) -> None:
    result = sandbox.run("import time\ntime.sleep(120)\nresult = 1", {}, timeout_seconds=5)
    assert not result.ok
    assert result.error == "timeout"
    assert result.seconds < 30


def test_a_cancel_stops_a_running_computation(sandbox: OpenShellSandbox) -> None:
    """Remediation R6, on the real OpenShell: a cancel mid-run ends the computation within
    seconds (it used to wait for the compute timeout) and leaves no sandbox behind."""
    import time

    from pel_core.agents.openshell import SandboxCanceled

    started: list[float] = []

    def cancel() -> bool:  # true a few seconds after the computation starts
        started.append(time.monotonic())
        return started[-1] - started[0] > 20

    with pytest.raises(SandboxCanceled):
        sandbox.run("import time\ntime.sleep(240)\nresult = 1", {}, timeout_seconds=200,
                    should_cancel=cancel)  # fmt: skip
    assert started[-1] - started[0] < 60  # not the 200 s compute timeout
    assert sandbox.reap() == 0


def test_nothing_is_left_behind(sandbox: OpenShellSandbox) -> None:
    run(sandbox, "result = 1")
    assert sandbox.reap() == 0
