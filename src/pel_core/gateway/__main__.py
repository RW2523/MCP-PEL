"""Run the test-mode gateway on loopback: ``python -m pel_core.gateway``.

Synthetic data only. In real mode this exits, because P1 has no real identity
provider or data source to serve.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from pel_core.gateway.app import LOOPBACK_HOST, MCP_PATH, build_dev_gateway
from pel_core.identity.dev import DEV_PRINCIPALS, DEV_SESSION_MINUTES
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
        settings = Settings()
    except ValidationError as error:
        print(f"invalid settings: {error.errors()[0]['msg']}", file=sys.stderr)
        return 2
    if settings.mode is not PelMode.TEST:
        print(
            "refusing to start: this phase has only a test-mode gateway over synthetic data. "
            "Real mode needs the identity provider and policy engine from P2.",
            file=sys.stderr,
        )
        return 2
    try:
        gateway = build_dev_gateway(settings)
    except MockOnlyFeatureError as error:
        print(f"refusing to start: {error}", file=sys.stderr)
        return 2

    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(name)s %(message)s")
    logging.getLogger("mcp").setLevel(logging.WARNING)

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


if __name__ == "__main__":
    sys.exit(main())
