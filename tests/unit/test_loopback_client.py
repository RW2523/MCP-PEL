"""MCP-PEL's clients for its own applications need no web certificates, obey no proxy setting and
trust no certificate authority. Found on a machine whose Python keeps its certificates in /etc/ssl:
a confined step may not read them there, so every model call failed."""

from __future__ import annotations

import ast
import http.server
import ssl
import threading
from pathlib import Path
from typing import Any

import httpcore2
import httpx2
import pytest

from pel_core import loopback
from pel_core.adapters.comfyui import ComfyUIAdapter
from pel_core.adapters.ollama import OllamaAdapter

SRC = Path(__file__).resolve().parents[2] / "src" / "pel_core"
OWN_APPLICATIONS = ("adapters", "inference", "sdk", "vector", "bench", "sandbox", "jobs")


def test_making_a_client_reads_no_certificate_file(monkeypatch: pytest.MonkeyPatch) -> None:
    def denied(*_: Any, **__: Any) -> None:
        raise PermissionError("/etc/ssl")  # what Landlock answers in a confined step

    monkeypatch.setattr(httpcore2, "default_ssl_context", denied)
    monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", denied)
    monkeypatch.setattr(ssl.SSLContext, "load_default_certs", denied)
    with pytest.raises(PermissionError):
        httpx2.Client()  # the library's own default does
    loopback.client(timeout=1).close()
    OllamaAdapter(profile=Path("/bin/true"))._client(1.0).close()
    ComfyUIAdapter(profile=Path("/bin/true"))._http().close()


def test_a_proxy_in_the_environment_never_sees_a_request(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    class Proxy(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.path)
            self.send_response(200)
            self.send_header("content-length", "0")
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("all_proxy", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.delenv("no_proxy", raising=False)
    try:
        with loopback.client(timeout=2) as http_client, pytest.raises(httpx2.ConnectError):
            http_client.get("http://127.0.0.1:9/")  # nothing listens there; the proxy is not asked
        assert seen == []
    finally:
        server.shutdown()
        server.server_close()


def test_no_certificate_authority_is_trusted(monkeypatch: pytest.MonkeyPatch) -> None:
    used: list[Any] = []
    monkeypatch.setattr(httpx2, "Client", lambda **options: used.append(options))
    loopback.client(timeout=1)
    context = used[0]["verify"]
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname
    assert context.get_ca_certs() == []
    assert used[0]["trust_env"] is False
    assert used[0]["follow_redirects"] is False


def test_every_client_for_an_own_application_is_this_one() -> None:
    found = []
    for folder in OWN_APPLICATIONS:
        for path in (SRC / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Call) and ast.unparse(node.func) in {
                    "httpx2.Client", "httpx2.get", "httpx2.post", "httpx2.stream",
                }:  # fmt: skip
                    found.append(f"{path.relative_to(SRC)}:{node.lineno}")
    assert found == [], "use pel_core.loopback.client"
