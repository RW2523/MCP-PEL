"""Controller side of the isolated executor (P3.7, ADR-0010).

Starts ``pel_core.sandbox.executor`` per job attempt with an empty environment, a new session and
a fresh owner-only work directory; sends the job, its execution grant and the grant's public key
on stdin; enforces a wall-clock timeout and cancellation by killing the whole process group; and
accepts back only one bounded JSON object of the expected shape. The executor's output carries no
authority: it is data the worker records.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.store import Job

MAX_OUTPUT_BYTES = 256 * 1024
_SCALARS = (str, int, float, bool, type(None))


class SandboxFailed(Exception):
    """The attempt did not produce an acceptable result. Carries a safe code only."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass
class SandboxRunner:
    work_root: Path
    memory_mib: int = 1024
    cpu_seconds: int = 60
    timeout_seconds: float = 120.0
    probe: bool = False
    """Test-only: allow the ``sandbox_probe`` capability. Never set in the gateway."""
    max_tasks: int = 32
    """Processes and threads the job may have at once (cgroup pids limit, P6.2)."""
    cgroup: bool | None = None
    """Run each job in its own systemd user scope with process and memory caps (audit D3).
    None: use it when this machine supports it."""

    def __post_init__(self) -> None:
        self.work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.work_root.chmod(0o700)
        if self.cgroup is None:
            self.cgroup = user_scopes_available()

    def run(
        self,
        job: Job,
        grant: SignedGrant,
        public_key: Ed25519PublicKey,
        should_cancel: Callable[[], bool] = lambda: False,
    ) -> dict[str, Any]:
        workdir = Path(tempfile.mkdtemp(prefix="job-", dir=self.work_root))
        command = [
            sys.executable, "-I", "-m", "pel_core.sandbox.executor",
            "--workdir", str(workdir),
            "--memory-mib", str(self.memory_mib),
            "--cpu-seconds", str(self.cpu_seconds),
        ]  # fmt: skip
        if self.probe:
            command.append("--probe")
        if not self.cgroup:
            command += ["--max-tasks", str(self.max_tasks)]  # no TasksMax without a scope (R52)
        environment = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        if self.cgroup:
            # A scope of its own: a pids limit and a memory limit for the whole job, children
            # included. ``env -i`` gives the executor the same two variables as before; the
            # session variables are only for systemd-run to reach the user manager.
            command = [
                SYSTEMD_RUN, "--user", "--scope", "--quiet",
                "-p", f"TasksMax={self.max_tasks}", "-p", f"MemoryMax={self.memory_mib}M",
                "-p", "MemorySwapMax=0", "--",
                ENV, "-i", "PATH=/usr/bin:/bin", "LANG=C.UTF-8", *command,
            ]  # fmt: skip
            environment |= _session_environment()
        message = json.dumps(
            {
                "job": {
                    "id": job.id, "attempts": job.attempts, "capability": job.capability,
                    "request_digest": job.request_digest, "tenant_id": job.tenant_id,
                    "user_id": job.user_id, "agent_id": job.agent_id, "request": job.request,
                },
                "grant": {
                    "grant_id": grant.grant_id, "key_id": grant.key_id,
                    "body_canonical": grant.body_canonical, "signature": grant.signature,
                },
                "public_key": public_key.public_bytes(
                    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
                ).decode("ascii"),
            }
        ).encode("utf-8")  # fmt: skip
        try:
            process = subprocess.Popen(  # noqa: S603 - fixed argv, our own module
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=environment,
                cwd=workdir,
                start_new_session=True,
                close_fds=True,
            )
            try:
                return self._collect(process, message, should_cancel)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                for pipe in (process.stdin, process.stdout):
                    if pipe is not None and not pipe.closed:
                        pipe.close()
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    def _collect(
        self, process: subprocess.Popen[bytes], message: bytes, should_cancel: Callable[[], bool]
    ) -> dict[str, Any]:
        if process.stdin is None or process.stdout is None:
            raise SandboxFailed("no_pipes")
        try:
            process.stdin.write(message)
            process.stdin.close()
        except BrokenPipeError:
            pass
        # Drain stdout while the child runs: a child writing more than the pipe buffer
        # (64 KiB) would otherwise block until the timeout. Bytes past the limit are read and
        # dropped so the child never blocks.
        received: list[bytes] = []
        total = [0]
        stdout = process.stdout

        def drain() -> None:
            while chunk := stdout.read(65536):
                if total[0] <= MAX_OUTPUT_BYTES:
                    received.append(chunk)
                total[0] += len(chunk)

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        deadline = time.monotonic() + self.timeout_seconds
        while process.poll() is None:
            if should_cancel():
                os.killpg(process.pid, signal.SIGKILL)
                raise SandboxFailed("canceled")
            if time.monotonic() > deadline:
                os.killpg(process.pid, signal.SIGKILL)
                raise SandboxFailed("timeout")
            time.sleep(0.02)
        reader.join(timeout=5)
        output = b"".join(received)
        if total[0] > MAX_OUTPUT_BYTES or reader.is_alive():
            raise SandboxFailed("output_too_large")
        try:
            document = json.loads(output)
        except ValueError:
            raise SandboxFailed("bad_output") from None
        if not isinstance(document, dict):
            raise SandboxFailed("bad_output")
        if document.get("ok") is not True:
            error = document.get("error")
            safe = (
                error if isinstance(error, str) and error.replace("_", "").isalnum() else "failed"
            )
            raise SandboxFailed(safe[:64])
        result = document.get("result")
        if not isinstance(result, dict) or not _check_scalars(result):
            raise SandboxFailed("bad_output")
        return result


def _check_scalars(value: Any) -> bool:
    if isinstance(value, dict):
        return all(isinstance(k, str) and _check_scalars(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_check_scalars(v) for v in value)
    return isinstance(value, _SCALARS)


SYSTEMD_RUN = "/usr/bin/systemd-run"
ENV = "/usr/bin/env"


def _session_environment() -> dict[str, str]:
    """Only what systemd-run needs to reach this user's systemd manager."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return {
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": os.environ.get(
            "DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus"
        ),
    }


def user_scopes_available() -> bool:
    """True when a systemd user scope with a pids limit can be created here."""
    if not (Path(SYSTEMD_RUN).is_file() and Path(ENV).is_file()):
        return False
    try:
        probe = subprocess.run(  # noqa: S603 - fixed argv
            [SYSTEMD_RUN, "--user", "--scope", "--quiet", "-p", "TasksMax=4", "--", "/bin/true"],
            env={"PATH": "/usr/bin:/bin", **_session_environment()},
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0
