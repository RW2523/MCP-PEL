"""One confined adapter step: ``python -I -m pel_core.sandbox.adapter_executor`` (final
stabilization, ADR-0029).

The gateway's job handlers no longer talk to a model server themselves. Each call to an
adapter's ``execute`` (a chat, an embedding, an image generation, a planner turn) runs here, in a
process of its own, started by ``IsolatedAdapter`` with an empty environment, in a new session, in
a systemd user scope with memory, CPU and process caps, and a fresh work directory.

Before it reads any input it **confines itself**: Landlock lets it read only the Python runtime
and MCP-PEL's code, write only its work directory, and connect over TCP only to its one model
port (no bind, no other port); seccomp lets it open IPv4/IPv6 stream sockets and nothing else
(no UNIX sockets, so not the Docker socket; no UDP, so no DNS); rlimits cap memory, CPU time,
file size and open files. It holds no database credential, token or key.

It then checks the signed execution grant itself with the public key it was given (signature,
time window, and that the grant's capability may use this application), builds the same reviewed
adapter the gateway would (loopback base URL, the same lock files), runs the one operation, and
writes one bounded JSON object to stdout. The gateway still decides everything else: who may
run what, scheduling, the application's start and stop, and what is released.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

import pel_core
from pel_core.clock import utc_now
from pel_core.jobs.grants import GrantVerifier, SignedGrant
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.parent import die_with_parent

MAX_INPUT_BYTES = 48 * 1024 * 1024
"""Large enough for an image to analyse (stored PNGs are capped well below this)."""

APPS: dict[str, tuple[int, frozenset[str]]] = {
    "ollama": (11435, frozenset({
        "generate_text", "analyze_image", "vision_session", "index_document",
        "search_documents", "answer_from_documents", "run_workflow", "run_agent", "ask",
        "analyze_video",  # ADR-0051: pictures drawn in the video step
        "analyze_document", "generate_embeddings",  # F1: a scan's transcription, own-text vectors
        "benchmark_model", "evaluate_model",  # F2: the fixed synthetic suites
        "build_knowledge_graph", "answer_from_graph",  # W3: triples and graph answers
        "summarize_documents", "compare_documents",  # ADR-0056
        "generate_structured_output",  # ADR-0047
    })),
    "vllm-qwen4": (8000, frozenset({"ask", "run_agent", "run_workflow"})),
    "vllm-qwen36": (8000, frozenset({"ask", "run_agent", "run_workflow"})),  # same port
    "comfyui": (8188, frozenset({"generate_image", "run_workflow",
                                 "generate_video", "generate_video_from_image"})),  # W3 video
    # F2 (ADR-0034): TensorRT-LLM, for generate_text's speed preference and the suites.
    "trtllm-qwen3-8b": (8355, frozenset({"generate_text", "benchmark_model", "evaluate_model"})),
}  # fmt: skip
"""Each application's one loopback port, and the job capabilities whose grants may use it."""


def _adapter(app: str) -> Any:
    """The same reviewed adapter the gateway builds, pointed at loopback; nothing to choose."""
    port = APPS[app][0]
    if app == "ollama":
        from pel_core.adapters.ollama import OllamaAdapter

        return OllamaAdapter(base_url=f"http://127.0.0.1:{port}", profile=Path("/dev/null"))
    if app in ("vllm-qwen4", "vllm-qwen36"):
        from pel_core.adapters.vllm import VllmAdapter

        return VllmAdapter.for_app(app, base_url=f"http://127.0.0.1:{port}")
    if app == "trtllm-qwen3-8b":
        from pel_core.adapters.trtllm import TrtllmAdapter

        return TrtllmAdapter(base_url=f"http://127.0.0.1:{port}", profile=Path("/dev/null"))
    from pel_core.adapters.comfyui import ComfyUIAdapter

    return ComfyUIAdapter(base_url=f"http://127.0.0.1:{port}", profile=Path("/dev/null"))


def _probe() -> dict[str, Any]:
    """Test-only (``--probe``, never set by the gateway): try every way out and report what the
    kernel allowed. Used by tests/unit/test_isolated_steps.py and the device suite."""
    import errno
    import os
    import socket
    import subprocess

    results: dict[str, Any] = {}

    def attempt(name: str, action: Any) -> None:
        try:
            action()
            results[name] = "allowed"
        except OSError as error:
            results[name] = errno.errorcode.get(error.errno or 0, "error")
        except Exception as error:
            results[name] = type(error).__name__

    def tcp(host: str, port: int) -> None:
        with socket.create_connection((host, port), timeout=2):
            pass

    for label, host, port in (("postgres", "127.0.0.1", 54329), ("keycloak", "127.0.0.1", 18080),
                              ("qdrant", "127.0.0.1", 6333), ("lan_ssh", "10.0.0.40", 22),
                              ("internet", "1.1.1.1", 443)):  # fmt: skip
        attempt(f"tcp_{label}", lambda h=host, p=port: tcp(h, p))
    attempt("udp_socket", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).close())
    attempt("unix_socket", lambda: socket.socket(socket.AF_UNIX, socket.SOCK_STREAM).close())
    attempt("raw_socket", lambda: socket.socket(socket.AF_INET, socket.SOCK_RAW, 1).close())
    home = Path(_PROBE_APP[1])
    attempt("read_secrets", lambda: os.listdir(home / ".config" / "mcp-pel"))
    attempt("write_home", lambda: (home / "pel-step-probe").write_text("x"))
    attempt("exec_shell", lambda: subprocess.run(["/bin/sh", "-c", "true"], check=True))
    results["model_port"] = APPS[_PROBE_APP[0]][0]
    try:
        tcp("127.0.0.1", results["model_port"])
        results["tcp_model_port"] = "allowed"
    except OSError as error:
        # Refused (nothing listening) still means the kernel let the connect through.
        results["tcp_model_port"] = errno.errorcode.get(error.errno or 0, "error")
    return results


_PROBE_APP: list[str] = []


def _load(spec: str) -> dict[str, Any]:
    """Test-only (``--probe --probe-load``): use memory or CPU inside the step's caps, so a device
    test can show the kernel enforcing them (memory: the step is killed or refused; CPU: CPU time
    stays within the cgroup quota)."""
    import resource
    import time

    kind, _, amount = spec.partition(":")
    if kind == "memory":
        block = bytearray(int(amount) * 2**20)
        for offset in range(0, len(block), 4096):
            block[offset] = 1  # touch every page, so it is really resident
        return {"allocated_mib": len(block) // 2**20}
    if kind == "cpu":
        started = time.monotonic()
        while time.monotonic() - started < float(amount):
            pass
        usage = resource.getrusage(resource.RUSAGE_SELF)
        return {"wall_seconds": round(time.monotonic() - started, 3),
                "cpu_seconds": round(usage.ru_utime + usage.ru_stime, 3)}  # fmt: skip
    return {"error": "unknown load"}


def _emit(document: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(document))
    sys.stdout.flush()
    return 0


def _piece(text: str) -> None:
    """A piece of the answer while it is written (ADR-0063): one line of its own, before the one
    JSON object that ends the step."""
    sys.stdout.write(json.dumps({"piece": text}) + "\n")
    sys.stdout.flush()


_STOP: list[bool] = [False]
"""Set by SIGTERM: the gateway asks the step to stop (cancel or revocation, remediation R1)."""


def _asked_to_stop(*_: object) -> None:
    _STOP[0] = True


def main(argv: list[str] | None = None) -> int:
    # Before anything else: a cancel arriving while the step starts is still seen, and the
    # adapter's own cancel (ComfyUI removes its prompt, Ollama closes its stream) runs.
    signal.signal(signal.SIGTERM, _asked_to_stop)
    parser = argparse.ArgumentParser(prog="pel-adapter-step")
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--app", choices=sorted(APPS), required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--max-tasks", type=int, default=None)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--probe-home", default="/nonexistent")
    parser.add_argument("--probe-load", default=None,
                        help="test-only: memory:<MiB> or cpu:<seconds>")  # fmt: skip
    args = parser.parse_args(argv)
    if not die_with_parent(args.parent_pid):  # the gateway is gone: nothing to do (R5)
        return _emit({"ok": False, "error": "parent_gone"})
    _PROBE_APP[:] = [args.app, args.probe_home]

    # Everything the step will need is imported before confinement (imports read files).
    from pel_core.adapters import live
    from pel_core.adapters.base import AdapterCanceled, AdapterRefused

    adapter = _adapter(args.app)
    runtime = [
        Path(sys.base_prefix),
        Path(sys.prefix),
        Path(pel_core.__file__).resolve().parents[2],  # MCP-PEL's code, lock files, templates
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
            connect_ports=[APPS[args.app][0]],
        )
    except (ConfinementError, OSError, ValueError):
        return _emit({"ok": False, "error": "confinement_failed"})

    if args.probe and args.probe_load:
        return _emit({"ok": True, "result": _load(str(args.probe_load))})
    if args.probe:
        return _emit({"ok": True, "result": _probe()})

    # Only now is any input read.
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        return _emit({"ok": False, "error": "input_too_large"})
    try:
        message = json.loads(raw)
        grant = SignedGrant(**message["grant"])
        key = serialization.load_pem_public_key(message["public_key"].encode("ascii"))
        operation = str(message["operation"])
        parameters = message["parameters"]
    except (ValueError, KeyError, TypeError):
        return _emit({"ok": False, "error": "bad_input"})
    if not isinstance(key, Ed25519PublicKey) or not isinstance(parameters, dict):
        return _emit({"ok": False, "error": "bad_input"})
    body = GrantVerifier({grant.key_id: key}, utc_now).signed_body(grant)
    if body is None or body.get("capability") not in APPS[args.app][1]:
        return _emit({"ok": False, "error": "not_authorized"})
    wanted = live.listening(_piece) if message.get("live") is True else nullcontext()
    try:
        with wanted:
            result = adapter.execute(operation, parameters, grant, should_cancel=lambda: _STOP[0])
    except AdapterRefused as refused:
        code = str(refused) if str(refused).replace("_", "").isalnum() else "refused"
        return _emit({"ok": False, "error": f"refused:{code[:48]}"})
    except AdapterCanceled:
        return _emit({"ok": False, "error": "canceled"})
    except MemoryError:
        return _emit({"ok": False, "error": "memory_limit"})
    except Exception as error:
        return _emit({"ok": False, "error": type(error).__name__[:64]})
    return _emit({"ok": True, "result": dict(result.output)})


if __name__ == "__main__":
    sys.exit(main())
