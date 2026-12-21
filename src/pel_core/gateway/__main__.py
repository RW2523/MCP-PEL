"""Run the gateway on loopback: ``python -m pel_core.gateway`` (test or real mode).

Test mode serves the in-memory slice with test identities. Real mode serves the same
capabilities through Keycloak tokens, the PostgreSQL registry, ledger and audit log, and signed
receipts, and refuses to start if any of those is missing. The data is synthetic in both.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from pel_core.gateway.app import (
    LOOPBACK_HOST,
    MCP_PATH,
    StartupError,
    build_dev_gateway,
    build_real_gateway,
)
from pel_core.identity.dev import DEV_PRINCIPALS, DEV_SESSION_MINUTES
from pel_core.policy import PolicyError
from pel_core.settings import MockOnlyFeatureError, PelMode, Settings


def _write_private_file(path: Path, content: str) -> None:
    """Create ``path`` readable by the owner only, replacing any earlier file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(content)


def main() -> int:
    try:
        settings = Settings.from_operator_file()
    except ValidationError as error:
        print(f"invalid settings: {error.errors()[0]['msg']}", file=sys.stderr)
        return 2
    except (OSError, RuntimeError) as error:
        print(f"invalid settings: {error}", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(name)s %(message)s")
    logging.getLogger("mcp").setLevel(logging.WARNING)
    if settings.mode is PelMode.REAL:
        return _run_real(settings)
    try:
        gateway = build_dev_gateway(settings)
    except (MockOnlyFeatureError, PolicyError) as error:
        print(f"refusing to start: {error}", file=sys.stderr)
        return 2

    url = f"http://{LOOPBACK_HOST}:{settings.port}{MCP_PATH}"
    tokens = {key: gateway.identity.issue_token(key) for key in DEV_PRINCIPALS}
    _write_private_file(
        settings.dev_token_file,
        json.dumps({"url": url, "valid_minutes": DEV_SESSION_MINUTES, "tokens": tokens}, indent=2),
    )
    print(
        f"MCP-PEL test-mode gateway (synthetic data only) on {url}\n"
        f"test tokens written to {settings.dev_token_file} (owner-readable, removed on exit)",
        file=sys.stderr,
    )
    try:
        uvicorn.run(
            gateway.app,
            host=LOOPBACK_HOST,
            port=settings.port,
            log_level="warning",
            access_log=False,
        )
    finally:
        settings.dev_token_file.unlink(missing_ok=True)
        gateway.close()
    return 0


def _run_real(settings: Settings) -> int:
    """Real mode: Keycloak tokens, PostgreSQL registry and ledger, signed receipts."""
    try:
        gateway = build_real_gateway(settings)
    except StartupError as error:
        print(f"refusing to start: {error}", file=sys.stderr)
        return 2
    gateway.start_worker()
    print(
        f"MCP-PEL gateway (real mode, synthetic data) on {settings.resource_url}; "
        f"policy {gateway.policies.version}; receipts signed by {gateway.signer.key_id}",
        file=sys.stderr,
    )
    try:
        uvicorn.run(
            gateway.app,
            host=LOOPBACK_HOST,
            port=settings.port,
            log_level="warning",
            access_log=False,
        )
    finally:
        gateway.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
