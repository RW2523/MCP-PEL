"""Prepare MCP-PEL for Tailscale HTTPS (ADR-0003, P2.8). Changes no network settings.

Checks that this tailnet issues HTTPS certificates for the Spark's name and that the current user
may run ``tailscale serve``, then writes two owner-only files outside the repository:

  ~/.config/mcp-pel/pel.env    gateway addresses (public URL, issuer, loopback key URL)
  ~/.config/mcp-pel/stack.env  Keycloak's public hostname for Compose

Exposure itself is a separate, explicit step: ``deploy/tailnet/serve.sh enable``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

CONFIG = Path.home() / ".config" / "mcp-pel"
TAILSCALE = "/usr/bin/tailscale"


def _status() -> dict[str, object]:
    out = subprocess.run(  # noqa: S603 - fixed argv
        [TAILSCALE, "status", "--json"], capture_output=True, text=True, check=True, timeout=20
    ).stdout
    return dict(json.loads(out))


def _write(path: Path, content: str) -> None:
    tmp = path.with_suffix(".tmp")
    descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(content)
    tmp.replace(path)


def main() -> int:
    status = _status()
    me = status.get("Self")
    name = str(me.get("DNSName", "") if isinstance(me, dict) else "").rstrip(".")
    if not name.endswith(".ts.net"):
        print("refusing: this machine has no Tailscale MagicDNS name", file=sys.stderr)
        return 1
    domains = status.get("CertDomains")
    if not isinstance(domains, list) or name not in domains:
        print(
            "not ready: HTTPS certificates are not enabled for this tailnet.\n"
            "  Owner action: Tailscale admin console > DNS > enable MagicDNS and HTTPS"
            " Certificates.",
            file=sys.stderr,
        )
        return 1
    probe = subprocess.run(  # noqa: S603 - fixed argv
        [TAILSCALE, "serve", "status"], capture_output=True, text=True, check=False, timeout=20
    )
    if probe.returncode != 0 or "denied" in (probe.stdout + probe.stderr).lower():
        print(
            "not ready: this user may not manage tailscale serve.\n"
            "  Owner action (once): sudo tailscale set --operator=$USER",
            file=sys.stderr,
        )
        return 1
    CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
    _write(
        CONFIG / "pel.env",
        f"PEL_PUBLIC_URL=https://{name}\n"
        f"PEL_ISSUER_URL=https://{name}:8443/realms/mcp-pel\n"
        "PEL_ISSUER_KEYS_URL=http://127.0.0.1:18080/realms/mcp-pel\n",
    )
    _write(
        CONFIG / "stack.env",
        # Static back channel: every endpoint Keycloak advertises is the https tailnet name.
        # Dynamic made it derive the token and keys endpoints from each request, and Tailscale
        # serve forwards plain http, so MCP hosts were told an http token endpoint and (rightly)
        # refused it (found in the Mac test, 2026-12-21). MCP-PEL itself never reads Keycloak's
        # discovery: it reaches the token and keys endpoints over loopback by fixed addresses.
        f"KC_HOSTNAME=https://{name}:8443\nKC_HOSTNAME_BACKCHANNEL_DYNAMIC=false\n",
    )
    print(f"prepared for https://{name}/mcp (issuer https://{name}:8443/realms/mcp-pel)")
    print(
        "next: make stack-up; uv run python tools/keycloak_setup.py; "
        "uv run pelctl seed-dev-registry; deploy/tailnet/serve.sh enable"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
