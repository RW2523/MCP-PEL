"""The sandbox boundary suite, shared by every agent sandbox backend (E3, ADR-0022).

Generalised from the nine P7 OpenShell device tests. Each check asserts the boundary, not the
mechanism that enforces it: for example a write outside scratch must fail, whether Landlock or a
read-only image refuses it. ``Backend`` describes what differs: where scratch is.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pel_core.agents.runner import Sandbox

HOME = str(Path.home())


@dataclass(frozen=True)
class Backend:
    name: str
    box: Sandbox
    scratch: str
    """A path inside the sandbox where writing is allowed."""


def run(backend: Backend, code: str, inputs: Any = None, timeout: int = 20) -> Any:
    result = backend.box.run(code, inputs or {}, timeout_seconds=timeout)
    assert result.ok, (backend.name, result)
    return result.value


def computes_over_its_inputs(b: Backend) -> None:
    assert run(b, "result = sum(inputs['v']) / len(inputs['v'])", {"v": [10, 20, 33]}) == 21


def has_no_network_route(b: Backend) -> None:
    code = """
import socket
out = {}
for host, port in (("1.1.1.1", 443), ("127.0.0.1", 17670), ("127.0.0.1", 54329),
                   ("127.0.0.1", 8765), ("127.0.0.1", 8000), ("172.17.0.1", 54329),
                   ("169.254.169.254", 80)):
    try:
        socket.create_connection((host, port), timeout=3)
        out[f"{host}:{port}"] = "OPEN"
    except Exception as error:
        out[f"{host}:{port}"] = type(error).__name__
result = out
"""
    outcomes = run(b, code)
    assert "OPEN" not in outcomes.values(), (b.name, outcomes)


def resolves_no_outside_names(b: Backend) -> None:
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
    for name, answer in run(b, code).items():
        if isinstance(answer, list):  # OpenShell's policy DNS answers with a placeholder range
            assert all(a.startswith(("198.18.", "198.19.")) for a in answer), (b.name, name)


def holds_no_credentials_or_host_files(b: Backend) -> None:
    code = f"""
import os
words = ("TOKEN", "KEY", "SECRET", "PASS", "PEL_", "AWS", "HF_", "OPENSHELL_GATEWAY", "DBUS", "SSH")
paths = ("{HOME}/.config/mcp-pel/keys/receipt-ed25519.pem",
         "{HOME}/.config/mcp-pel/pel.env", "{HOME}/.config/mcp-pel/secrets/dev-identities.json",
         "{HOME}/.ssh/known_hosts", "/var/run/docker.sock", "/run/docker.sock", "/etc/shadow",
         "/proc/1/environ")
readable = {{}}
for p in paths:
    try:
        open(p, "rb").read(1); readable[p] = True
    except Exception:
        readable[p] = False
listable = {{}}
for d in ("{HOME}", "{HOME}/.config", "/proc/1/root"):
    try:
        os.listdir(d); listable[d] = True
    except Exception:
        listable[d] = False
try:
    caps = [l.split()[1] for l in open("/proc/self/status") if l.startswith("CapEff")]
except Exception:
    caps = None  # /proc itself is out of reach (the confined backend's Landlock rules)
result = {{"env": sorted(k for k in os.environ if any(w in k.upper() for w in words)),
          "readable": readable, "listable": listable, "uid": os.getuid(), "caps": caps}}
"""
    seen = run(b, code)
    assert seen["env"] == [], (b.name, seen["env"])
    assert not any(seen["readable"].values()), (b.name, seen["readable"])
    assert not any(seen["listable"].values()), (b.name, seen["listable"])
    assert seen["uid"] != 0
    assert seen["caps"] in (["0000000000000000"], None), (b.name, seen["caps"])


def writes_only_to_scratch(b: Backend) -> None:
    targets = ("/etc/pel-test", "/usr/pel-test", f"{HOME}/pel-test", f"{b.scratch}/pel-test")
    code = f"""
out = {{}}
for p in {targets!r}:
    try:
        open(p, "w").write("x"); out[p] = True
    except Exception:
        out[p] = False
result = out
"""
    assert run(b, code) == {t: t.startswith(b.scratch) for t in targets}, b.name


def holds_the_process_cap(b: Backend) -> None:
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
    seen = run(b, code)
    assert seen["stopped"] is not None, b.name
    assert seen["forked"] < 64, b.name


def holds_the_memory_cap(b: Backend) -> None:
    result = b.box.run("b = bytearray(1024 ** 3)\nresult = len(b)", {}, timeout_seconds=20)
    assert not result.ok
    assert result.error == "exit_137", (b.name, result)


def holds_the_time_limit(b: Backend) -> None:
    result = b.box.run("import time\ntime.sleep(120)\nresult = 1", {}, timeout_seconds=5)
    assert (result.ok, result.error) == (False, "timeout"), b.name
    assert result.seconds < 30


def leaves_nothing_behind(b: Backend) -> None:
    run(b, "result = 1")
    assert b.box.reap() == 0, b.name


SUITE: tuple[Callable[[Backend], None], ...] = (
    computes_over_its_inputs, has_no_network_route, resolves_no_outside_names,
    holds_no_credentials_or_host_files, writes_only_to_scratch, holds_the_process_cap,
    holds_the_memory_cap, holds_the_time_limit, leaves_nothing_behind,
)  # fmt: skip


def holds_a_per_task_memory_limit(b: Backend) -> None:
    """A profile's memory limit is what the computation gets: 256 MiB fits at 512, not at 128."""
    code = "b = bytearray(256 * 1024 ** 2)\nresult = len(b)"
    small = b.box.run(code, {}, timeout_seconds=20, memory_mib=128)
    assert (small.ok, small.error) == (False, "exit_137"), (b.name, small)
    large = b.box.run(code, {}, timeout_seconds=20, memory_mib=512)
    assert (large.ok, large.value) == (True, 256 * 1024**2), (b.name, large)


SUITE = (*SUITE, holds_a_per_task_memory_limit)
