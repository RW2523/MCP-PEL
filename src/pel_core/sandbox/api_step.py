"""One call to a private application inside a confined step (ADR-0052): ``python -I -m
pel_core.sandbox.api_step``.

Started by ``run_confined`` with an empty environment. It confines itself (Landlock, seccomp,
rlimits; it may run no program and connect to **one port on this computer**) before it reads the
call and the application's own key from stdin. The gateway built the path, headers and body from a
reviewed file; the step follows no redirect and returns one bounded JSON answer. It never sees a
person, a grant, a token of MCP-PEL or a database.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import pel_core
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.parent import die_with_parent

MAX_INPUT_BYTES = 128 * 1024
MAX_ANSWER_BYTES = 200 * 1024


def _emit(document: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(document))
    sys.stdout.flush()
    return 0


def call(client: Any, message: dict[str, Any]) -> dict[str, Any]:
    """``unknown_outcome`` says the request left but no whole answer came: it may have happened."""
    import httpx2

    from pel_core.structured import strict_json

    try:
        with client.stream(
            message["method"], message["path"], json=message["body"],
            headers={**message["headers"], "Accept": "application/json"},
        ) as response:  # fmt: skip
            data = b""
            for chunk in response.iter_bytes():
                data += chunk
                if len(data) > MAX_ANSWER_BYTES:
                    return {"ok": False, "error": "api_answer_too_large"}
            status = response.status_code
    except (httpx2.ConnectError, httpx2.ConnectTimeout):
        return {"ok": False, "error": "api_unreachable"}
    except httpx2.HTTPError:
        return {"ok": False, "error": "api_unknown_outcome"}
    if not 200 <= status < 300:
        kind = "api_refused" if 400 <= status < 500 else "api_failed"
        return {"ok": False, "error": kind}
    if not data.strip():
        return {"ok": True, "result": {"status": status, "body": None}}
    try:
        body = strict_json(data.decode("utf-8"))
    except ValueError:
        return {"ok": False, "error": "api_answer_not_json"}
    return {"ok": True, "result": {"status": status, "body": body}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--max-tasks", type=int, default=None)
    args = parser.parse_args(argv)
    if not die_with_parent(args.parent_pid):
        return _emit({"ok": False, "error": "parent_gone"})

    # Everything the step needs is imported before confinement (imports read files).
    from pel_core import loopback, structured  # noqa: F401

    runtime = [
        Path(sys.base_prefix),
        Path(sys.prefix),
        Path(pel_core.__file__).resolve().parents[2],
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
            connect_ports=[args.port],
        )
    except (ConfinementError, OSError, ValueError):
        return _emit({"ok": False, "error": "confinement_failed"})

    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        return _emit({"ok": False, "error": "input_too_large"})
    try:
        message = json.loads(raw)
        timeout = float(message["timeout"])
        path = message["path"]
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//"):
            raise ValueError
        with loopback.client(base_url=f"http://127.0.0.1:{args.port}", timeout=timeout) as client:
            return _emit(call(client, message))
    except (ValueError, KeyError, TypeError):
        return _emit({"ok": False, "error": "bad_input"})
    except Exception as error:
        return _emit({"ok": False, "error": type(error).__name__[:64]})


if __name__ == "__main__":
    sys.exit(main())
