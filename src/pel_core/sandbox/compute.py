"""Agent computation under MCP-PEL's own confinement: the second sandbox backend (E3, ADR-0022).

``ConfinedSandbox`` offers the same interface and result codes as ``OpenShellSandbox``.

**How a computation runs.**
- Each computation gets a fresh process (``python -I -m pel_core.sandbox.compute``) with an empty
  environment and a new session.
- On this Spark it runs in its own systemd user scope, with a memory cap, a process cap and no
  swap.
- It confines itself before reading anything: Landlock, seccomp and rlimits
  (``pel_core.sandbox.confine``).

**What it can and cannot reach.**
- It can read the Python runtime and write only its own owner-only scratch directory.
- It cannot open a socket, read the host's files, or see any credential.
- The code is forked once more. Its own output goes to /dev/null, and only the JSON value it sets
  as ``result`` travels back through a pipe, at most ``MAX_OUTPUT_BYTES``.

**Limits.** The controller kills the whole process group at the time limit or on cancellation,
and removes the scratch directory. The output is untrusted data, exactly as from OpenShell.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pel_core.agents.openshell import (
    MAX_CODE_BYTES,
    MAX_INPUT_BYTES,
    MAX_OUTPUT_BYTES,
    ComputeResult,
    SandboxCanceled,
    SandboxError,
    checked_files,
)
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.parent import die_with_parent
from pel_core.sandbox.scope import ENV, SYSTEMD_RUN, session_environment, user_scopes_available

PREFIX = "compute-"
WORK = "work"
"""Inside a computation's scratch directory: the workspace files, when given."""
EXIT_NO_RESULT = 4
EXIT_MEMORY = 137
"""A MemoryError at the address-space limit ends like a kill at a cgroup memory cap."""


@dataclass
class ConfinedSandbox:
    work_root: Path
    memory_mib: int = 256
    cpu_seconds: int = 30
    max_tasks: int = 64
    cgroup: bool | None = None
    """Run in a systemd user scope (memory and process caps for the whole tree). None: when
    available."""

    def __post_init__(self) -> None:
        self.work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.work_root.chmod(0o700)
        if self.cgroup is None:
            self.cgroup = user_scopes_available()

    def healthy(self) -> bool:
        return platform.system() == "Linux" and platform.machine() == "aarch64"

    def reap(self) -> int:
        """Remove scratch directories left by a crashed controller."""
        removed = 0
        for entry in self.work_root.glob(f"{PREFIX}*"):
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
                removed += 1
        return removed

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
        """As ``OpenShellSandbox.run``: with ``files``, the code runs inside a folder holding them,
        and what it writes there is removed with the scratch directory."""
        memory = self.memory_mib if memory_mib is None else memory_mib
        if not 64 <= memory <= 4096:
            raise SandboxError("bad_limits")
        code_bytes = code.encode()
        input_bytes = json.dumps(inputs, allow_nan=False).encode()
        if len(code_bytes) > MAX_CODE_BYTES or len(input_bytes) > MAX_INPUT_BYTES:
            raise SandboxError("too_large")
        workspace = checked_files(files) if files is not None else None
        if should_cancel():
            raise SandboxCanceled
        workdir = Path(tempfile.mkdtemp(prefix=PREFIX, dir=self.work_root))
        started = time.monotonic()
        try:
            for name, data in (("code.py", code_bytes), ("input.json", input_bytes)):
                path = workdir / name
                path.write_bytes(data)
                path.chmod(0o600)
            if workspace is not None:
                work = workdir / WORK
                work.mkdir(mode=0o700)
                for relative, data in workspace:  # plain relative paths (checked_files)
                    target = work / relative
                    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    with open(target, "xb", opener=_private) as handle:
                        handle.write(data)
            command = [
                sys.executable, "-I", "-m", "pel_core.sandbox.compute",
                "--workdir", str(workdir), "--memory-mib", str(memory),
                "--cpu-seconds", str(self.cpu_seconds),
                "--parent-pid", str(os.getpid()),  # dies with the gateway (R5)
            ]  # fmt: skip
            environment = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
            if self.cgroup:
                command = [
                    SYSTEMD_RUN, "--user", "--scope", "--quiet",
                    "-p", f"TasksMax={self.max_tasks}", "-p", f"MemoryMax={memory}M",
                    "-p", "MemorySwapMax=0", "--",
                    ENV, "-i", "PATH=/usr/bin:/bin", "LANG=C.UTF-8", *command,
                ]  # fmt: skip
                environment |= session_environment()
            else:
                command += ["--max-tasks", str(self.max_tasks)]
            process = subprocess.Popen(  # noqa: S603 - fixed argv, our own module
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, env=environment, cwd=workdir,
                start_new_session=True, close_fds=True,
            )  # fmt: skip
            try:
                return self._collect(process, timeout_seconds, should_cancel, started)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                if process.stdout is not None:
                    process.stdout.close()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    @staticmethod
    def _collect(
        process: subprocess.Popen[bytes],
        timeout_seconds: int,
        should_cancel: Callable[[], bool],
        started: float,
    ) -> ComputeResult:
        stdout = process.stdout
        if stdout is None:
            raise SandboxError("no_pipes")
        received: list[bytes] = []
        total = [0]

        def drain() -> None:
            while chunk := stdout.read(65536):
                if total[0] <= MAX_OUTPUT_BYTES + 1:
                    received.append(chunk)
                total[0] += len(chunk)

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        deadline = started + timeout_seconds
        while process.poll() is None:
            if should_cancel():
                os.killpg(process.pid, signal.SIGKILL)
                raise SandboxCanceled
            if time.monotonic() > deadline:
                os.killpg(process.pid, signal.SIGKILL)
                return ComputeResult(False, None, "timeout", time.monotonic() - started)
            time.sleep(0.01)
        reader.join(timeout=5)
        seconds = time.monotonic() - started
        if total[0] > MAX_OUTPUT_BYTES + 1:
            return ComputeResult(False, None, "too_large", seconds)
        lines = [line for line in b"".join(received).splitlines() if line.strip()]
        try:
            document = json.loads(lines[-1]) if lines else None
        except ValueError:
            document = None
        code = process.returncode
        if code == 0 and isinstance(document, dict) and set(document) == {"result"}:
            return ComputeResult(True, document["result"], None, seconds)
        if isinstance(document, dict) and document.get("error") == "no_result":
            return ComputeResult(False, None, "no_result", seconds)
        if isinstance(document, dict) and document.get("error") == "confinement_failed":
            raise SandboxError("confinement_failed")  # never run unconfined: a sandbox failure
        if code == 0:
            return ComputeResult(False, None, "bad_output", seconds)
        if code < 0:  # killed by a signal (for example the cgroup's OOM kill)
            code = 128 - code
        return ComputeResult(False, None, f"exit_{min(max(code, 1), 255)}", seconds)


def _private(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


# --- the confined side -------------------------------------------------------------------------


def _emit(document: dict[str, Any], status: int = 0) -> int:
    sys.stdout.write(json.dumps(document) + "\n")
    sys.stdout.flush()
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pel_core.sandbox.compute")
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--max-tasks", type=int)
    args = parser.parse_args(argv)
    if not die_with_parent(args.parent_pid):  # the gateway is gone: nothing to do (R5)
        return 4
    workdir = args.workdir.resolve()
    runtime = [Path(sys.base_prefix), Path(sys.prefix), Path("/usr"), Path("/lib"),
               Path("/etc/ld.so.cache"), Path("/dev/urandom")]  # fmt: skip
    try:
        confine(read_only=runtime, read_write=[workdir, Path("/dev/null")],
                memory_mib=args.memory_mib, cpu_seconds=args.cpu_seconds,
                max_tasks=args.max_tasks)  # fmt: skip
    except (ConfinementError, OSError, ValueError):
        return _emit({"error": "confinement_failed"}, 3)
    # Only now is any input read.
    try:
        code = (workdir / "code.py").read_text()
        inputs = json.loads((workdir / "input.json").read_text())
    except (OSError, ValueError):
        return _emit({"error": "bad_input"}, 2)
    if (workdir / WORK).is_dir():
        os.chdir(workdir / WORK)  # a workspace: the code runs inside it
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:  # the agent's code: its own prints go nowhere; only the result travels back
        os.close(read)
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        status = 0
        try:
            scope: dict[str, Any] = {"inputs": inputs, "__name__": "__agent__"}
            exec(compile(code, "agent_code", "exec"), scope)  # noqa: S102 - confined, by design
            if "result" in scope:
                data = json.dumps({"result": scope["result"]}, allow_nan=False).encode()
            else:
                data, status = json.dumps({"error": "no_result"}).encode(), EXIT_NO_RESULT
        except MemoryError:
            data, status = b"", EXIT_MEMORY
        except BaseException:
            data, status = b"", 1
        view = memoryview(data[: MAX_OUTPUT_BYTES + 1])
        while view:
            view = view[os.write(write, view) :]
        os._exit(status)
    os.close(write)
    out = b""
    while len(out) <= MAX_OUTPUT_BYTES:
        chunk = os.read(read, MAX_OUTPUT_BYTES + 1 - len(out))
        if not chunk:
            break
        out += chunk
    if len(out) > MAX_OUTPUT_BYTES:
        os.kill(pid, signal.SIGKILL)
    _, waited = os.waitpid(pid, 0)
    sys.stdout.buffer.write(out[: MAX_OUTPUT_BYTES + 1] + b"\n")
    sys.stdout.flush()
    status = os.waitstatus_to_exitcode(waited)
    return 128 - status if status < 0 else status


if __name__ == "__main__":
    raise SystemExit(main())
