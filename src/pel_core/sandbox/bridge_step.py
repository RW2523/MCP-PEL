"""One bridged MCP tool call inside a confined step (D1, ADR-0043): ``python -I -m
pel_core.sandbox.bridge_step``.

Started by ``run_confined`` with an empty environment and a fresh work folder. It confines itself
(Landlock, seccomp, rlimits; **no network at all**; the Python interpreter is the one program it
may run) before it reads the call from stdin, then starts the reviewed server module as its own
child over stdio. The child inherits every layer. It initializes, lists the server's tools,
checks the called tool's definition against the reviewed digest, calls it and returns only the
structured result, bounded. It never sees a person, a grant, a token or a database.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import pel_core
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.parent import die_with_parent

MAX_INPUT_BYTES = 256 * 1024
MAX_RESULT_BYTES = 256 * 1024
LOADER = Path("/usr/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1")
MODULE = re.compile(r"^pel_core\.bridge\.servers\.[a-z][a-z0-9_]{1,40}$")


def _emit(document: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(document))
    sys.stdout.flush()
    return 0


async def _call(module: str, remote: str, digest: str, arguments: dict[str, Any],
                timeout: float) -> dict[str, Any]:  # fmt: skip
    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    from pel_core.bridge.config import remote_digest

    params = StdioServerParameters(command=sys.executable, args=["-I", "-m", module], env={})
    with anyio.fail_after(timeout):
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            found = next((t for t in listed.tools if t.name == remote), None)
            if found is None:
                return {"ok": False, "error": "bridge_tool_missing"}
            definition = found.model_dump(mode="json", by_alias=True, exclude_none=True)
            if remote_digest(definition) != digest:
                return {"ok": False, "error": "bridge_tool_changed"}
            result = await session.call_tool(remote, arguments)
    structured = getattr(result, "structured_content", None)
    if getattr(result, "is_error", False):
        return {"ok": False, "error": "bridge_tool_error"}
    if not isinstance(structured, dict):
        return {"ok": False, "error": "bridge_unstructured"}
    if len(json.dumps(structured)) > MAX_RESULT_BYTES:
        return {"ok": False, "error": "bridge_result_too_large"}
    return {"ok": True, "result": structured}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--max-tasks", type=int, default=None)
    args = parser.parse_args(argv)
    if not die_with_parent(args.parent_pid):
        return _emit({"ok": False, "error": "parent_gone"})

    # Everything the step needs is imported before confinement (imports read files).
    import anyio
    import mcp.client.stdio  # noqa: F401

    from pel_core.bridge import config as _bridge_config  # noqa: F401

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
            executables=[Path(sys.executable).resolve(), LOADER],
        )
    except (ConfinementError, OSError, ValueError):
        return _emit({"ok": False, "error": "confinement_failed"})

    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        return _emit({"ok": False, "error": "input_too_large"})
    try:
        message = json.loads(raw)
        module, remote, digest = message["module"], message["remote"], message["digest"]
        arguments, timeout = message["arguments"], float(message["timeout"])
    except (ValueError, KeyError, TypeError):
        return _emit({"ok": False, "error": "bad_input"})
    if not (isinstance(module, str) and MODULE.match(module) and isinstance(arguments, dict)
            and isinstance(remote, str) and isinstance(digest, str)):  # fmt: skip
        return _emit({"ok": False, "error": "bad_input"})
    try:
        return _emit(anyio.run(_call, module, remote, digest, arguments, timeout))
    except TimeoutError:
        return _emit({"ok": False, "error": "bridge_timeout"})
    except Exception:  # the server misbehaved; its text is never passed on
        return _emit({"ok": False, "error": "bridge_failed"})


if __name__ == "__main__":
    raise SystemExit(main())
