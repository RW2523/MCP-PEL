"""Controller side of the isolated executor (P3.7, ADR-0010).

Starts ``pel_core.sandbox.executor`` per job attempt with an empty environment, a new session and
a fresh owner-only work directory; sends the job, its execution grant and the grant's public key
on stdin; enforces a wall-clock timeout and cancellation by killing the whole process group; and
accepts back only one bounded JSON object of the expected shape. The executor's output carries no
authority: it is data the worker records.
"""

from __future__ import annotations

import contextlib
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
from pel_core.sandbox.scope import ENV, SYSTEMD_RUN
from pel_core.sandbox.scope import session_environment as _session_environment
from pel_core.sandbox.scope import user_scopes_available as user_scopes_available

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
        message = {
            "job": {
                "id": job.id, "attempts": job.attempts, "capability": job.capability,
                "request_digest": job.request_digest, "tenant_id": job.tenant_id,
                "user_id": job.user_id, "agent_id": job.agent_id, "request": job.request,
            },
            "grant": grant_document(grant),
            "public_key": public_key_pem(public_key),
        }  # fmt: skip
        return run_confined(
            ["pel_core.sandbox.executor", *(["--probe"] if self.probe else [])],
            message, work_root=self.work_root, memory_mib=self.memory_mib,
            cpu_seconds=self.cpu_seconds, max_tasks=self.max_tasks, cgroup=bool(self.cgroup),
            timeout_seconds=self.timeout_seconds, should_cancel=should_cancel,
        )  # fmt: skip


def grant_document(grant: SignedGrant) -> dict[str, str]:
    return {"grant_id": grant.grant_id, "key_id": grant.key_id,
            "body_canonical": grant.body_canonical, "signature": grant.signature}  # fmt: skip


def public_key_pem(key: Ed25519PublicKey) -> str:
    return key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("ascii")


CONFINED_MODULES = (
    "pel_core.sandbox.executor",
    "pel_core.sandbox.adapter_executor",
    "pel_core.sandbox.document_extract",  # F1: PDF, DOCX, XLSX, PPTX, no network
    "pel_core.sandbox.speech_step",  # A1 (ADR-0050): speech, no network
    "pel_core.sandbox.video_step",
    "pel_core.sandbox.api_step",  # ADR-0051: ffmpeg on one stored video, no network
    "pel_core.sandbox.bridge_step",  # D1 (ADR-0043): one bridged MCP call, no network
)
"""The only modules ``run_confined`` starts: each confines itself before reading its input."""


def run_confined(
    module: list[str],
    message: dict[str, Any],
    *,
    work_root: Path,
    memory_mib: int,
    cpu_seconds: int,
    max_tasks: int,
    cgroup: bool,
    timeout_seconds: float,
    should_cancel: Callable[[], bool],
    max_output: int = MAX_OUTPUT_BYTES,
    cpu_quota_percent: int | None = None,
    cancel_grace_seconds: float = 0.0,
    on_piece: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run one of MCP-PEL's confined modules (``python -I -m <module> ...``) with an empty
    environment, a new session, a fresh owner-only work directory and, where this machine allows
    it, a systemd user scope with memory, process and CPU caps for the whole process tree. The
    module confines itself before it reads ``message`` from stdin. Timeout and cancellation kill
    the process group; only one bounded JSON object of the expected shape is accepted back. With
    ``cancel_grace_seconds``, a cancel first asks the module to stop (SIGTERM) so it can undo its
    own work elsewhere (an adapter step removes its prompt from the model server), and kills the
    group only if it has not exited by then (remediation R1). With ``on_piece``, the module may
    write lines of exactly ``{"piece": "..."}`` before that object; each is handed on as it
    arrives (ADR-0063), and any other line makes the step's output invalid."""
    if not module or module[0] not in CONFINED_MODULES:
        raise ValueError("not one of MCP-PEL's confined modules")
    workdir = Path(tempfile.mkdtemp(prefix="job-", dir=work_root))
    command = [
        sys.executable, "-I", "-m", module[0], *module[1:],
        "--workdir", str(workdir),
        "--memory-mib", str(memory_mib),
        "--cpu-seconds", str(cpu_seconds),
        "--parent-pid", str(os.getpid()),  # the step dies with the gateway (R5)
    ]  # fmt: skip
    if not cgroup:
        command += ["--max-tasks", str(max_tasks)]  # no TasksMax without a scope (R52)
    environment = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    if cgroup:
        # A scope of its own: a pids limit and a memory limit for the whole job, children
        # included (and a CPU share when asked). ``env -i`` gives the module the same two
        # variables as before; the session variables are only for systemd-run.
        properties = ["-p", f"TasksMax={max_tasks}", "-p", f"MemoryMax={memory_mib}M",
                      "-p", "MemorySwapMax=0"]  # fmt: skip
        if cpu_quota_percent is not None:
            properties += ["-p", f"CPUQuota={cpu_quota_percent}%"]
        command = [
            SYSTEMD_RUN, "--user", "--scope", "--quiet", *properties, "--",
            ENV, "-i", "PATH=/usr/bin:/bin", "LANG=C.UTF-8", *command,
        ]  # fmt: skip
        environment |= _session_environment()
    payload = json.dumps(message).encode("utf-8")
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
            return _collect(process, payload, should_cancel, timeout_seconds, max_output,
                            cancel_grace_seconds, on_piece)  # fmt: skip
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
            for pipe in (process.stdin, process.stdout):
                if pipe is not None and not pipe.closed:
                    pipe.close()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _stop(process: subprocess.Popen[bytes], grace_seconds: float) -> None:
    """Ask the group to stop, give it ``grace_seconds`` to clean up, then kill what is left."""
    if grace_seconds > 0:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=grace_seconds)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


def _collect(
    process: subprocess.Popen[bytes],
    message: bytes,
    should_cancel: Callable[[], bool],
    timeout_seconds: float,
    max_output: int,
    cancel_grace_seconds: float = 0.0,
    on_piece: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    if process.stdin is None or process.stdout is None:
        raise SandboxFailed("no_pipes")
    stdin = process.stdin

    # Write in the background: a large input (an image) must not block on a child that has not
    # started reading yet, or cancellation and the timeout would not be seen.
    def feed() -> None:
        try:
            stdin.write(message)
            stdin.close()
        except (BrokenPipeError, ValueError, OSError):
            pass

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    # Drain stdout while the child runs: a child writing more than the pipe buffer (64 KiB)
    # would otherwise block until the timeout. Bytes past the limit are read and dropped so the
    # child never blocks.
    received: list[bytes] = []
    total = [0]
    stdout = process.stdout

    bad_piece = [False]

    def drain() -> None:
        while chunk := stdout.read(65536):
            if total[0] <= max_output:
                received.append(chunk)
            total[0] += len(chunk)

    def drain_pieces(hand_on: Callable[[str], None]) -> None:
        # os.read: what has arrived, not a full buffer. Lines are pieces; the rest is the result.
        rest = b""
        while chunk := os.read(stdout.fileno(), 65536):
            total[0] += len(chunk)
            if total[0] > max_output or bad_piece[0]:
                continue  # read and dropped, so the child never blocks
            *lines, rest = (rest + chunk).split(b"\n")
            for line in lines:
                piece = _piece(line)
                if piece is None:
                    bad_piece[0] = True
                    break
                hand_on(piece)
        received.append(rest)

    reader = threading.Thread(
        target=drain if on_piece is None else lambda: drain_pieces(on_piece), daemon=True
    )
    reader.start()
    deadline = time.monotonic() + timeout_seconds
    while process.poll() is None:
        if should_cancel():
            _stop(process, cancel_grace_seconds)
            raise SandboxFailed("canceled")
        if time.monotonic() > deadline:
            os.killpg(process.pid, signal.SIGKILL)
            raise SandboxFailed("timeout")
        time.sleep(0.02)
    reader.join(timeout=5)
    output = b"".join(received)
    if total[0] > max_output or reader.is_alive():
        raise SandboxFailed("output_too_large")
    if bad_piece[0]:
        raise SandboxFailed("bad_output")
    try:
        document = json.loads(output)
    except ValueError:
        raise SandboxFailed("bad_output") from None
    if not isinstance(document, dict):
        raise SandboxFailed("bad_output")
    if document.get("ok") is not True:
        error = document.get("error")
        safe = (
            error
            if isinstance(error, str) and error.replace("_", "").replace(":", "").isalnum()
            else "failed"
        )
        raise SandboxFailed(safe[:64])
    result = document.get("result")
    if not isinstance(result, dict) or not _check_scalars(result):
        raise SandboxFailed("bad_output")
    return result


def _piece(line: bytes) -> str | None:
    try:
        document = json.loads(line)
    except ValueError:
        return None
    if not isinstance(document, dict) or set(document) != {"piece"}:
        return None
    return document["piece"] if isinstance(document["piece"], str) else None


def _check_scalars(value: Any) -> bool:
    if isinstance(value, dict):
        return all(isinstance(k, str) and _check_scalars(v) for k, v in value.items())
    if isinstance(value, list):
        return all(_check_scalars(v) for v in value)
    return isinstance(value, _SCALARS)
