"""The one HTTP client for MCP-PEL's own applications on this machine.

Ollama, vLLM, TensorRT-LLM, ComfyUI and Qdrant are reached over plain http on 127.0.0.1, so a client
for them never needs web certificates. The library's default client loads them anyway when it is
made; where the Python installation keeps them in ``/etc/ssl``, a confined step may not read them
and every model call failed (found on GitHub's ARM64 machine, 2026-12-27). It also obeys proxy
settings in the environment, which would hand a prompt or an API key to the proxy. This client
does neither: it trusts no certificate authority, so an https address fails instead of working by
accident, ignores the environment and follows no redirect.
"""

from __future__ import annotations

import ssl

import httpx2


def client(
    *, timeout: float, transport: httpx2.BaseTransport | None = None, base_url: str = ""
) -> httpx2.Client:
    return httpx2.Client(
        base_url=base_url,
        timeout=timeout,
        transport=transport,
        follow_redirects=False,
        trust_env=False,
        verify=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
    )
