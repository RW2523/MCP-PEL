"""Sandboxed computation for agent workers, enforced by NVIDIA OpenShell (P7).

One computation, one sandbox: create → upload two files → run → delete, about 1.5 s on this
Spark. The sandbox runs under MCP-PEL's reviewed policy (``deploy/openshell/agent-compute-policy
.yaml``, pinned here by SHA-256), in a pinned image, with the workload's network set to none and
no network rules, so every outbound connection is refused and names outside the policy never
reach an upstream resolver (OpenShell 0.1.12 ``policy_dns``; verified on the device and in the
source). Landlock is a hard requirement, the workload runs as UID 1500 with no capabilities, 64
processes, a memory and CPU cap.

What goes in: the agent's code and a JSON document of values MCP-PEL chose to give it (never a
path, never a credential), uploaded as files so they stay out of process lists, container metadata
and OpenShell's sandbox records. What comes out: at most ``MAX_OUTPUT_BYTES`` of JSON from
standard output, which the caller treats as untrusted.

The CLI is driven with fixed argument lists (no shell), a minimal environment and MCP-PEL's own
client certificate; the gateway listens on 127.0.0.1 only and requires that certificate.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pel_core.coding.paths import safe_path

OPENSHELL_VERSION = "0.1.12"
POLICY_SHA256 = (
    "d6297af1d4f6cac46946a07d2bdaccea3e88ccb653b611e22ff4e4f5c81421b9"  # pragma: allowlist secret
)
"""SHA-256 of the reviewed sandbox policy; a different file is refused."""
NAME_PREFIX = "pel-agent-"
MAX_CODE_BYTES = 8_000
MAX_INPUT_BYTES = 64_000
MAX_OUTPUT_BYTES = 16_000
MAX_FILES = 2_000
MAX_FILES_BYTES = 8 * 1024 * 1024
"""A workspace given with ``files`` (the coder's tests, ADR-0023)."""
_NAME = re.compile(r"^pel-agent-[0-9a-f]{8}$")
"""OpenShell caps sandbox names at 19 characters."""

BOOTSTRAP = """\
import json, os, sys
LIMIT = __LIMIT__
if os.path.exists("/sandbox/in/work.tar"):
    # A workspace (the coder's tests): unpacked with the "data" filter, which refuses links,
    # devices, absolute paths and anything outside the folder, then the code runs inside it.
    import tarfile
    os.makedirs("/sandbox/work", mode=0o700, exist_ok=True)
    with tarfile.open("/sandbox/in/work.tar") as archive:
        archive.extractall("/sandbox/work", filter="data")
    os.chdir("/sandbox/work")
r, w = os.pipe()
pid = os.fork()
if pid == 0:
    # The agent's code runs here: its own prints go nowhere, and only the result travels back.
    os.close(r)
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    code = 0
    try:
        inputs = json.load(open("/sandbox/in/input.json"))
        scope = {"inputs": inputs, "__name__": "__agent__"}
        exec(compile(open("/sandbox/in/code.py").read(), "agent_code", "exec"), scope)
        if "result" in scope:
            data = json.dumps({"result": scope["result"]}, allow_nan=False).encode()
        else:
            data, code = json.dumps({"error": "no_result"}).encode(), 4
    except BaseException:
        data, code = b"", 1
    view = memoryview(data[: LIMIT + 1])
    while view:
        view = view[os.write(w, view):]
    os._exit(code)
os.close(w)
out = b""
while len(out) <= LIMIT:
    chunk = os.read(r, LIMIT + 1 - len(out))
    if not chunk:
        break
    out += chunk
if len(out) > LIMIT:
    os.kill(pid, 9)
_, status = os.waitpid(pid, 0)
sys.stdout.buffer.write(out[: LIMIT + 1] + b"\\n")
sys.stdout.flush()
code = os.waitstatus_to_exitcode(status)
sys.exit(128 - code if code < 0 else code)  # killed by a signal: 128 + signal, as a shell
""".replace("__LIMIT__", str(MAX_OUTPUT_BYTES))
"""Runs inside the sandbox: the agent's code sees ``inputs`` and must set ``result``."""


def checked_files(files: Mapping[str, bytes]) -> list[tuple[str, bytes]]:
    """The workspace files, refused unless every path is plain and the sizes fit."""
    if len(files) > MAX_FILES or sum(len(d) for d in files.values()) > MAX_FILES_BYTES:
        raise SandboxError("too_large")
    checked = []
    for path, data in sorted(files.items()):
        if safe_path(path) is None or not isinstance(data, bytes):
            raise SandboxError("bad_files")
        checked.append((path, data))
    return checked


def workspace_archive(files: Mapping[str, bytes]) -> bytes:
    """A tar of plain files only: fixed owner, mode and time, so nothing else travels with them."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for path, data in checked_files(files):
            info = tarfile.TarInfo(path)
            info.size, info.mode, info.mtime, info.type = len(data), 0o600, 0, tarfile.REGTYPE
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


CANCEL_POLL_SECONDS = 0.2
"""How often a running computation checks for a cancel."""


class SandboxError(Exception):
    """The sandbox could not run the computation (not a result of the code)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class SandboxCanceled(Exception):
    pass


@dataclass(frozen=True)
class ComputeResult:
    ok: bool
    value: Any
    """The JSON value the code set as ``result`` when ``ok``."""
    error: str | None
    """A fixed code when not ``ok``: timeout, exit_<n>, no_result, bad_output, too_large."""
    seconds: float


_LOOPBACK_GATEWAY = re.compile(r"https://127\.0\.0\.1:[1-9][0-9]{3,4}")


@dataclass(frozen=True)
class OpenShellConfig:
    binary: Path
    cli_config_home: Path
    policy: Path
    endpoint: str = "https://127.0.0.1:17670"
    memory: str = "256Mi"
    cpu: str = "1"
    policy_sha256: str = POLICY_SHA256

    def __post_init__(self) -> None:
        if _LOOPBACK_GATEWAY.fullmatch(self.endpoint) is None:
            raise ValueError("the OpenShell gateway is reached on loopback only")

    @classmethod
    def default(cls, repo_root: Path) -> OpenShellConfig:
        home = Path.home()
        return cls(
            binary=home / ".local/share/mcp-pel/openshell/bin/openshell",
            cli_config_home=home / ".config/mcp-pel/openshell/cli",
            policy=repo_root / "deploy/openshell/agent-compute-policy.yaml",
        )


def policy_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class OpenShellSandbox:
    def __init__(
        self,
        config: OpenShellConfig,
        runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
        starter: Callable[..., subprocess.Popen[str]] = subprocess.Popen,
    ) -> None:
        self._config = config
        self._run = runner
        self._start = starter
        """Starts ``sandbox exec`` as a process the run watches, so a cancel stops it at once
        (remediation R6) instead of after the compute timeout."""

    # --- the CLI ---------------------------------------------------------------------------

    def _env(self) -> dict[str, str]:
        return {
            "PATH": "/usr/bin:/bin",
            "HOME": str(Path.home()),
            "XDG_CONFIG_HOME": str(self._config.cli_config_home),
            "OPENSHELL_GATEWAY_ENDPOINT": self._config.endpoint,
            "NO_COLOR": "1",
        }

    def _cli(self, *args: str, timeout: float) -> subprocess.CompletedProcess[str]:
        try:
            return self._run(
                [str(self._config.binary), *args],
                env=self._env(),
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise SandboxError("cli_timeout") from None
        except OSError:
            raise SandboxError("cli_missing") from None

    def _cli_watched(
        self, *args: str, timeout: float, should_cancel: Callable[[], bool]
    ) -> subprocess.CompletedProcess[str]:
        """``_cli`` for a long call: checks ``should_cancel`` while it runs and kills the client
        on a cancel or timeout; deleting the sandbox (``run``'s ``finally``) ends the work."""
        try:
            process = self._start(
                [str(self._config.binary), *args], env=self._env(), stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )  # fmt: skip
        except OSError:
            raise SandboxError("cli_missing") from None
        deadline = time.monotonic() + timeout
        while True:
            try:
                out, err = process.communicate(timeout=CANCEL_POLL_SECONDS)
            except subprocess.TimeoutExpired:
                pass
            else:
                return subprocess.CompletedProcess(process.args, process.returncode, out, err)
            if should_cancel() or time.monotonic() > deadline:
                canceled = should_cancel()
                process.kill()
                process.communicate()
                if canceled:
                    raise SandboxCanceled
                raise SandboxError("cli_timeout")

    def healthy(self) -> bool:
        """The gateway answers with MCP-PEL's certificate and runs the pinned version."""
        try:
            status = self._cli("status", timeout=15)
        except SandboxError:
            return False
        out = status.stdout
        return (
            status.returncode == 0
            and "Status: Connected" in out
            and "Authentication: Authenticated (mTLS" in out
            and f"Version: {OPENSHELL_VERSION}" in out
        )

    def reap(self) -> int:
        """Delete sandboxes MCP-PEL left behind (a crash between create and delete)."""
        listing = self._cli("sandbox", "list", timeout=20)
        removed = 0
        for line in listing.stdout.splitlines():
            name = line.split()[0] if line.split() else ""
            if _NAME.match(name):
                self._cli("sandbox", "delete", name, timeout=60)
                removed += 1
        return removed

    # --- one computation --------------------------------------------------------------------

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
        """Run ``code`` over ``inputs``. With ``files``, the code runs inside a folder holding
        them (a workspace); what it writes there is discarded with the sandbox."""
        memory = f"{memory_mib}Mi" if memory_mib is not None else self._config.memory
        if memory_mib is not None and not 64 <= memory_mib <= 4096:
            raise SandboxError("bad_limits")
        code_bytes = code.encode()
        input_bytes = json.dumps(inputs, allow_nan=False).encode()
        if len(code_bytes) > MAX_CODE_BYTES or len(input_bytes) > MAX_INPUT_BYTES:
            raise SandboxError("too_large")
        archive = workspace_archive(files) if files is not None else None
        if policy_digest(self._config.policy) != self._config.policy_sha256:
            raise SandboxError("policy_changed")
        if should_cancel():
            raise SandboxCanceled
        name = f"{NAME_PREFIX}{secrets.token_hex(4)}"
        staging = Path(tempfile.mkdtemp(prefix="pel-agent-"))
        started = time.monotonic()
        try:
            os.chmod(staging, 0o700)
            uploads = {
                "code.py": code_bytes,
                "input.json": input_bytes,
                "main.py": BOOTSTRAP.encode(),
            }
            if archive is not None:
                uploads["work.tar"] = archive
            for filename, data in uploads.items():
                path = staging / filename
                path.write_bytes(data)
                os.chmod(path, 0o600)
            created = self._cli(
                "sandbox", "create", "--name", name, "--detach", "--no-tty",
                "--no-auto-providers", "--policy", str(self._config.policy),
                "--memory", memory, "--cpu", self._config.cpu,
                "--timeout", "60", "--", "sleep", str(timeout_seconds + 60),
                timeout=90,
            )  # fmt: skip
            if created.returncode != 0:
                raise SandboxError("create_failed")
            for filename in uploads:
                uploaded = self._cli(
                    "sandbox", "upload", name, str(staging / filename), f"/sandbox/in/{filename}",
                    timeout=60,
                )  # fmt: skip
                if uploaded.returncode != 0:
                    raise SandboxError("upload_failed")
            if should_cancel():
                raise SandboxCanceled
            try:
                ran = self._cli_watched(
                    "sandbox", "exec", "--name", name, "--no-tty",
                    "--timeout", str(timeout_seconds), "--", "python3", "-I", "/sandbox/in/main.py",
                    timeout=timeout_seconds + 15, should_cancel=should_cancel,
                )  # fmt: skip
            except SandboxError as error:
                if error.reason == "cli_timeout":
                    return ComputeResult(False, None, "timeout", time.monotonic() - started)
                raise
            return self._result(ran, time.monotonic() - started)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            with contextlib.suppress(SandboxError):  # reap() removes it at the next start
                self._cli("sandbox", "delete", name, timeout=60)

    @staticmethod
    def _result(ran: subprocess.CompletedProcess[str], seconds: float) -> ComputeResult:
        out = ran.stdout
        if len(out.encode()) > MAX_OUTPUT_BYTES:
            return ComputeResult(False, None, "too_large", seconds)
        lines = [line for line in out.splitlines() if line.strip()]
        try:
            document = json.loads(lines[-1]) if lines else None
        except ValueError:
            document = None
        if ran.returncode == 0 and isinstance(document, dict) and set(document) == {"result"}:
            return ComputeResult(True, document["result"], None, seconds)
        if isinstance(document, dict) and document.get("error") == "no_result":
            return ComputeResult(False, None, "no_result", seconds)
        if ran.returncode == 0:
            return ComputeResult(False, None, "bad_output", seconds)
        if ran.returncode == 124:  # `sandbox exec --timeout` stopped it
            return ComputeResult(False, None, "timeout", seconds)
        code = ran.returncode if 0 < ran.returncode < 256 else 255
        return ComputeResult(False, None, f"exit_{code}", seconds)
