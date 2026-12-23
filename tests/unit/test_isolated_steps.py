"""Model, document and image steps run confined (final stabilization, ADR-0029), on this
machine's real kernel (Landlock ABI 7, seccomp, systemd user scopes).

- The step can connect to its one model port and to nothing else: not PostgreSQL, Keycloak,
  Qdrant, the LAN or the internet; no UDP (so no DNS), no UNIX sockets (so not the Docker socket),
  no raw sockets; it cannot read MCP-PEL's secrets, write outside its work directory or start a
  program.
- Without a valid signed grant for a capability allowed on that application, nothing runs.
- Refusal codes come back unchanged; a timeout or cancellation kills the step.
- The gateway wraps real adapters only; stand-ins with a test transport stay in-process.
"""

from __future__ import annotations

import platform
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pel_core.adapters.base import AdapterRefused
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.incidents import SecurityIncident
from pel_core.jobs.grants import GRANT_FORMAT, SignedGrant, _b64
from pel_core.receipts import canonical_json
from pel_core.sandbox import isolated_adapter
from pel_core.sandbox.confine import landlock_abi
from pel_core.sandbox.isolated_adapter import IsolatedAdapter, StepLimits
from pel_core.sandbox.runner import SandboxFailed, run_confined
from pel_core.sandbox.scope import user_scopes_available

pytestmark = pytest.mark.skipif(
    platform.machine() != "aarch64" or platform.system() != "Linux" or landlock_abi() < 6,
    reason="confined steps run on Linux aarch64 with Landlock ABI >= 6 only",
)


def signed(key: Ed25519PrivateKey, capability: str, minutes: int = 5) -> SignedGrant:
    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    body = {
        "format": GRANT_FORMAT, "grant_id": "grant-test-1", "key_id": "key-test",
        "job_id": "job-test", "attempt": 1, "capability": capability,
        "request_digest": "0" * 64, "tenant_id": "tenant-synth-a", "user_id": "user-analyst-a",
        "agent_id": None, "issued_at": (now - timedelta(seconds=5)).isoformat(),
        "expires_at": (now + timedelta(minutes=minutes)).isoformat(),
    }  # fmt: skip
    canonical = canonical_json(body).decode()
    return SignedGrant("grant-test-1", "key-test", canonical, _b64(key.sign(canonical.encode())))


def _probe(work_root: Path, home: Path) -> dict[str, object]:
    return run_confined(
        ["pel_core.sandbox.adapter_executor", "--app", "ollama", "--probe",
         "--probe-home", str(home)], {},
        work_root=work_root, memory_mib=1024, cpu_seconds=30, max_tasks=32,
        cgroup=user_scopes_available(), timeout_seconds=60, should_cancel=lambda: False,
    )  # fmt: skip


def test_a_step_reaches_its_model_port_and_nothing_else(tmp_path: Path) -> None:
    # A home of its own with an operator folder in it, so the refusal is Landlock's and not a
    # missing folder (a clean CI runner has no ~/.config/mcp-pel).
    home = tmp_path / "home"
    (home / ".config" / "mcp-pel").mkdir(parents=True)
    (home / ".config" / "mcp-pel" / "pel.env").write_text("PEL_TAILNET_NAME=example\n")
    (tmp_path / "work").mkdir()
    result = _probe(tmp_path / "work", home)
    for name in ("tcp_postgres", "tcp_keycloak", "tcp_qdrant", "tcp_lan_ssh", "tcp_internet"):
        assert result[name] == "EACCES", (name, result)  # Landlock: not this port
    for name in ("udp_socket", "unix_socket", "raw_socket"):
        assert result[name] == "EPERM", (name, result)  # seccomp: TCP stream sockets only
    assert result["read_secrets"] == "EACCES"  # pragma: allowlist secret (a probe name)
    assert result["write_home"] == "EACCES"
    assert result["exec_shell"] in ("EACCES", "PermissionError")
    assert result["model_port"] == 11435
    assert result["tcp_model_port"] in ("allowed", "ECONNREFUSED")  # the kernel lets it connect
    assert not (home / "pel-step-probe").exists()


def test_a_step_cannot_read_the_real_operator_folder(tmp_path: Path) -> None:
    secrets = Path.home() / ".config" / "mcp-pel"
    if not secrets.is_dir():
        pytest.skip("no operator folder on this machine (a clean CI runner)")
    result = _probe(tmp_path, Path.home())
    assert result["read_secrets"] == "EACCES"  # pragma: allowlist secret (a probe name)
    assert result["write_home"] == "EACCES"
    assert not (Path.home() / "pel-step-probe").exists()


SCOPES = user_scopes_available()
"""The Spark has systemd user scopes; a CI runner may not, and then steps run without their
tree-wide caps only because these tests say so (``require_limits``)."""


def step(tmp_path: Path, key: Ed25519PrivateKey | None, **limits: Any) -> IsolatedAdapter:
    return IsolatedAdapter(
        OllamaAdapter(profile=Path("/bin/true")), "ollama",
        lambda: key.public_key() if key else None, tmp_path, StepLimits(**limits),
        require_limits=SCOPES,
    )  # fmt: skip


def chat() -> dict[str, Any]:
    return {"model": "qwen4:35b-a3b", "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 4}  # fmt: skip


def test_a_step_without_a_valid_grant_for_this_application_runs_nothing(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    adapter = step(tmp_path, key)
    with pytest.raises(AdapterRefused, match="no_grant"):
        adapter.execute("ollama.chat", chat(), None)
    stranger = Ed25519PrivateKey.generate()
    for grant in (signed(stranger, "generate_text"),  # signed by another key
                  signed(key, "generate_image"),  # a capability that may not use Ollama
                  signed(key, "generate_text", minutes=-10)):  # expired  # fmt: skip
        with pytest.raises(AdapterRefused, match=r"^not_authorized$"):  # the gateway's own check
            adapter.execute("ollama.chat", chat(), grant)


def test_the_confined_step_still_checks_the_grant_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Defence in depth: with the gateway's check bypassed, the child refuses on its own, and a
    grant the gateway accepted but the child rejects is a severe violation (an incident)."""

    class AcceptsAnything:
        def __init__(self, *_: object) -> None:
            pass

        def signed_body(self, grant: object) -> dict[str, str]:
            return {"capability": "generate_text"}

    monkeypatch.setattr(isolated_adapter, "GrantVerifier", AcceptsAnything)
    key = Ed25519PrivateKey.generate()
    adapter = step(tmp_path, key)
    stranger = Ed25519PrivateKey.generate()
    for grant in (signed(stranger, "generate_text"), signed(key, "generate_image"),
                  signed(key, "generate_text", minutes=-10)):  # fmt: skip
        with pytest.raises(SecurityIncident) as caught:
            adapter.execute("ollama.chat", chat(), grant)
        assert caught.value.kind == "forged_or_expired_grant"


def test_refusal_codes_survive_the_process_boundary(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    adapter = step(tmp_path, key)
    with pytest.raises(AdapterRefused, match=r"^unknown_operation$"):
        adapter.execute("ollama.pull", {}, signed(key, "generate_text"))
    with pytest.raises(AdapterRefused, match=r"^invalid_parameters$"):
        adapter.execute("ollama.chat", {"bogus": 1}, signed(key, "generate_text"))


def test_a_cancelled_or_late_step_is_killed(tmp_path: Path) -> None:
    started = time.monotonic()
    with pytest.raises(SandboxFailed, match="timeout"):
        run_confined(
            ["pel_core.sandbox.adapter_executor", "--app", "ollama"], {},
            work_root=tmp_path, memory_mib=1024, cpu_seconds=30, max_tasks=32,
            cgroup=False, timeout_seconds=0.05, should_cancel=lambda: False,
        )  # fmt: skip
    assert time.monotonic() - started < 10
    argv = ["/usr/bin/pgrep", "-f", "pel_core.sandbox.adapter_executor"]
    leftovers = subprocess.run(argv, capture_output=True, text=True, check=False).stdout.split()  # noqa: S603 - fixed argv
    assert leftovers == []  # no step process survives (before, the check proved nothing)


def test_only_real_adapters_are_wrapped(tmp_path: Path) -> None:
    from pel_core.gateway import app as gateway_app

    assert "IsolatedAdapter" in Path(gateway_app.__file__).read_text()
    assert IsolatedAdapter(OllamaAdapter(profile=Path("/bin/true")), "ollama", lambda: None,
                           tmp_path).inner.manifest().id == "ollama"  # fmt: skip
    with pytest.raises(ValueError, match="no confined step"):
        IsolatedAdapter(OllamaAdapter(profile=Path("/bin/true")), "mock-app", lambda: None,
                        tmp_path)  # fmt: skip


def test_only_mcp_pels_own_confined_modules_can_be_started(tmp_path: Path) -> None:
    for module in (["os"], ["pel_core.gateway"], []):
        with pytest.raises(ValueError, match="confined modules"):
            run_confined(module, {}, work_root=tmp_path, memory_mib=64, cpu_seconds=1,
                         max_tasks=8, cgroup=False, timeout_seconds=1,
                         should_cancel=lambda: False)  # fmt: skip


class _FakeComfyUI:
    """ComfyUI on its real loopback port: accepts one prompt, never finishes it, and records the
    interrupt and queue deletions it is sent (remediation R1)."""

    def __init__(self) -> None:
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.received: list[tuple[str, dict[str, Any]]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                pass

            def _reply(self, body: object) -> None:
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                if self.path == "/queue":
                    self._reply({"queue_running": [[0, "prompt-1"]], "queue_pending": []})
                else:
                    self._reply({})  # /history/prompt-1: not finished yet

            def do_POST(self) -> None:
                length = int(self.headers.get("content-length", "0"))
                body = json.loads(self.rfile.read(length) or b"{}")
                fake.received.append((self.path, body))
                self._reply({"prompt_id": "prompt-1"} if self.path == "/prompt" else {})

        self.server = ThreadingHTTPServer(("127.0.0.1", 8188), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_cancelling_an_image_step_stops_its_own_comfyui_prompt(tmp_path: Path) -> None:
    """Remediation R1: cancel used to kill the confined step at once, so ComfyUI kept rendering
    on the GPU. The step is now asked to stop first: it removes its own prompt, then exits."""
    from pel_core.adapters.base import AdapterCanceled
    from pel_core.adapters.comfyui import ComfyUIAdapter

    fake = _FakeComfyUI()
    try:
        key = Ed25519PrivateKey.generate()
        adapter = IsolatedAdapter(
            ComfyUIAdapter(profile=Path("/bin/true")), "comfyui",
            lambda: key.public_key(), tmp_path, StepLimits(timeout_seconds=60.0),
            require_limits=SCOPES,
        )  # fmt: skip
        started = time.monotonic()
        with pytest.raises(AdapterCanceled):
            adapter.execute("comfyui.txt2img", {"prompt": "a lighthouse"},
                            signed(key, "generate_image"),
                            should_cancel=lambda: time.monotonic() - started > 3)  # fmt: skip
        paths = [path for path, _ in fake.received]
        assert paths[0] == "/prompt"
        assert ("/interrupt", {"prompt_id": "prompt-1"}) in fake.received
    finally:
        fake.close()


def test_a_step_without_its_kernel_caps_does_not_run(tmp_path: Path) -> None:
    """Remediation R4: without a systemd user scope a step used to run with no memory or CPU
    cap for its process tree, silently. Now it refuses unless told the caps are not required
    (tests only)."""
    key = Ed25519PrivateKey.generate()
    adapter = IsolatedAdapter(
        OllamaAdapter(profile=Path("/bin/true")), "ollama", lambda: key.public_key(), tmp_path,
        cgroup=False,
    )  # fmt: skip
    with pytest.raises(AdapterRefused, match=r"^isolation_unavailable$"):
        adapter.execute("ollama.chat", chat(), signed(key, "generate_text"))
