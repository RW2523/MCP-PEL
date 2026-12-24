"""The isolated job executor: ``python -I -m pel_core.sandbox.executor`` (P3.7, ADR-0010).

Started by ``SandboxRunner`` with an empty environment, in a new session, in a per-job work
directory. It imports what it needs, **confines itself** (Landlock, seccomp, rlimits), and only
then reads the job from stdin. It verifies the execution grant itself with the public key it is
given, runs the one registered handler, and writes one JSON object to stdout. It holds no
database credentials, no tokens and no network access, and cannot start programs.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

import pel_core
from pel_core.clock import utc_now
from pel_core.jobs.grants import GrantVerifier, SignedGrant
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, mock_long_task
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.parent import die_with_parent

MAX_INPUT_BYTES = 1024 * 1024
HANDLERS = {"mock_long_task": mock_long_task}


def _probe(job: Job, should_cancel: Any) -> dict[str, Any]:
    """Test-only: report what the sandbox lets this process do. Enabled by ``--probe`` only."""
    import os
    import socket
    import subprocess
    import time

    outcome: dict[str, Any] = {}

    def attempt(name: str, action: Any) -> None:
        try:
            action()
            outcome[name] = "allowed"
        except (OSError, MemoryError, subprocess.SubprocessError) as error:
            outcome[name] = f"blocked:{type(error).__name__}"

    target = job.request.get("read_path", "/etc/passwd")
    attempt("tcp", lambda: socket.create_connection(("127.0.0.1", 54329), timeout=1))
    attempt("unix_socket", lambda: socket.socket(socket.AF_UNIX).connect("/var/run/docker.sock"))
    attempt("read_outside", lambda: Path(target).read_bytes())
    attempt(
        "write_outside",
        lambda: Path(job.request.get("write_path", "/etc/pel-probe")).write_text("x"),
    )
    attempt("write_workdir", lambda: Path("probe.txt").write_text("x"))
    attempt("run_program", lambda: subprocess.run(["/usr/bin/id"], check=True, capture_output=True))
    attempt("allocate", lambda: bytearray(int(job.request.get("allocate_mib", 1)) * 1024 * 1024))
    outcome["environment"] = sorted(os.environ)
    if job.request.get("fork_many"):
        started = 0
        for _ in range(int(job.request["fork_many"])):
            try:
                if os.fork() == 0:
                    time.sleep(2)
                    os._exit(0)
                started += 1
            except OSError:
                break
        outcome["forked"] = started
    if job.request.get("pad_bytes"):
        outcome["pad"] = "x" * int(job.request["pad_bytes"])
    if job.request.get("sleep_seconds"):
        import time

        time.sleep(float(job.request["sleep_seconds"]))
    return {"probe": outcome}


def _job(payload: dict[str, Any]) -> Job:
    epoch = datetime.fromtimestamp(0, UTC)
    return Job(
        id=str(payload["id"]),
        tenant_id=str(payload["tenant_id"]),
        user_id=str(payload["user_id"]),
        agent_id=payload.get("agent_id"),
        client_id="-",
        grant_id=None,
        request_digest=str(payload["request_digest"]),
        capability=str(payload["capability"]),
        side_effect="none",
        state=JobState.RUNNING,
        attempts=int(payload["attempts"]),
        max_attempts=1,
        lease_owner=None,
        lease_expires_at=None,
        not_before=epoch,
        deadline=epoch,
        request=dict(payload["request"]),
        result=None,
        error_code=None,
    )


def _emit(document: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(document, separators=(",", ":")))
    sys.stdout.flush()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pel-executor")
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--max-tasks", type=int, default=None)
    args = parser.parse_args(argv)
    if not die_with_parent(args.parent_pid):  # the gateway is gone: nothing to do (R5)
        return 4
    handlers: dict[str, Any] = dict(HANDLERS)
    if args.probe:
        handlers["sandbox_probe"] = _probe
    runtime = [
        Path(sys.base_prefix),
        Path(sys.prefix),
        Path(pel_core.__file__).resolve().parents[1],
        Path("/usr"),
        Path("/lib"),
        Path("/etc/ld.so.cache"),
        Path("/dev/urandom"),
    ]
    try:
        confine(
            read_only=runtime,
            read_write=[args.workdir.resolve(), Path("/dev/null")],
            memory_mib=args.memory_mib,
            cpu_seconds=args.cpu_seconds,
            max_tasks=args.max_tasks,
        )
    except (ConfinementError, OSError, ValueError):
        return _emit({"ok": False, "error": "confinement_failed"})

    # Only now is any input read.
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        return _emit({"ok": False, "error": "input_too_large"})
    try:
        message = json.loads(raw)
        job = _job(message["job"])
        grant = SignedGrant(**message["grant"])
        key = serialization.load_pem_public_key(message["public_key"].encode("ascii"))
    except (ValueError, KeyError, TypeError):
        return _emit({"ok": False, "error": "bad_input"})
    if not isinstance(key, Ed25519PublicKey):
        return _emit({"ok": False, "error": "bad_input"})
    if not GrantVerifier({grant.key_id: key}, utc_now).verify(grant, job):
        return _emit({"ok": False, "error": "not_authorized"})
    handler = handlers.get(job.capability)
    if handler is None:
        return _emit({"ok": False, "error": "unknown_capability"})
    try:
        result = handler(job, lambda: False)
    except Canceled:
        return _emit({"ok": False, "error": "canceled"})
    except MemoryError:
        return _emit({"ok": False, "error": "memory_limit"})
    except Exception as error:
        return _emit({"ok": False, "error": type(error).__name__[:64]})
    return _emit({"ok": True, "result": result})


if __name__ == "__main__":
    sys.exit(main())
