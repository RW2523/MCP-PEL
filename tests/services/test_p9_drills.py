"""P9 failure drills on this Spark (opt-in: ``make spark-smoke`` or ``pytest -m spark``).

Each drill stops or restarts one of MCP-PEL's own services (never anything else on this Spark),
checks that MCP-PEL fails closed while it is down and recovers when it is back, and leaves the
service running:
- PostgreSQL restarted under a live gateway: a call before and after succeeds; nothing is
  released while the database is away;
- the OpenShell gateway stopped: agent sandboxes refuse; started again: they work;
- Keycloak stopped: no new token can be issued; a token issued before keeps working only until it
  expires (keys are cached); started again: sign-in works.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine

from pel_core.agents.openshell import OpenShellConfig, OpenShellSandbox, SandboxError
from tests.services.conftest import LiveReal, Tokens, new_grant

pytestmark = pytest.mark.spark

ROOT = Path(__file__).resolve().parents[2]
AGGREGATE = {"operation": "calculate_average", "resource": "finance_db",
             "parameters": {"field": "salary_usd", "department": "engineering"}}  # fmt: skip


def run(*argv: str) -> None:
    subprocess.run(list(argv), check=True, capture_output=True, timeout=180)  # noqa: S603


def wait_healthy(container: str, seconds: float = 180) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = subprocess.run(  # noqa: S603 - fixed argv
            ["docker", "inspect", "-f", "{{.State.Health.Status}}", container],  # noqa: S607
            capture_output=True, text=True, check=False,
        ).stdout.strip()  # fmt: skip
        if state == "healthy":
            return
        time.sleep(2)
    raise AssertionError(f"{container} did not become healthy")


def wait_for_keycloak(seconds: float = 120) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            ready = httpx2.get("http://127.0.0.1:18080/realms/mcp-pel/.well-known/openid-configuration",
                               timeout=5)  # fmt: skip
            if ready.status_code == 200:
                return
        except httpx2.HTTPError:
            pass
        time.sleep(2)
    raise AssertionError("Keycloak did not come back")


def test_postgres_restart_under_a_live_gateway(
    live_real: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    before = live_real.call(token, "compute_privately", AGGREGATE)
    assert before.get("isError") is not True
    run("docker", "stop", "mcp-pel-postgres")
    try:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "compute_privately", "arguments": AGGREGATE}}  # fmt: skip
        down = live_real.post(body, token)
        # Fails closed: a fixed 503, no detail, nothing released without the ledger.
        assert down.status_code == 503
        assert down.json() == {"error": "unavailable"}
    finally:
        run("docker", "start", "mcp-pel-postgres")
        wait_healthy("mcp-pel-postgres")
        wait_for_keycloak()  # it keeps its own data in PostgreSQL and reconnects by itself
    after = live_real.call(token, "compute_privately", AGGREGATE)
    assert after.get("isError") is not True, after
    assert (
        after["structuredContent"]["result"]["value"]
        == before["structuredContent"]["result"]["value"]
    )


def test_openshell_down_means_no_sandbox_and_back_means_working() -> None:
    sandbox = OpenShellSandbox(OpenShellConfig.default(ROOT))
    assert sandbox.healthy()
    run("systemctl", "--user", "stop", "mcp-pel-openshell-gateway.service")
    try:
        assert not sandbox.healthy()
        with pytest.raises(SandboxError):
            sandbox.run("result = 1", {}, timeout_seconds=5)
    finally:
        run("systemctl", "--user", "start", "mcp-pel-openshell-gateway.service")
    deadline = time.monotonic() + 60
    while not sandbox.healthy():
        assert time.monotonic() < deadline, "OpenShell did not come back"
        time.sleep(1)
    assert sandbox.run("result = 2 + 2", {}, timeout_seconds=20).value == 4
    assert sandbox.reap() == 0


def test_keycloak_down_means_no_new_tokens_and_back_means_sign_in(
    live_real: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    wait_for_keycloak()
    new_grant(migrator, "user-analyst-a")
    issued_before = tokens.password("pel-test-runner", "analyst-a")
    run("docker", "stop", "mcp-pel-keycloak")
    try:
        with pytest.raises(httpx2.HTTPError):
            httpx2.post(identities["token_endpoint"], data={"grant_type": "password"}, timeout=5)
        # A token issued before stays valid until it expires (at most 5 minutes): the gateway
        # verifies it against cached keys. Registry revocation still applies at once.
        still = live_real.call(issued_before, "compute_privately", AGGREGATE)
        assert still.get("isError") is not True
    finally:
        run("docker", "start", "mcp-pel-keycloak")
        wait_healthy("mcp-pel-keycloak", 300)
        wait_for_keycloak()
    fresh = tokens.password("pel-test-runner", "analyst-a")
    assert live_real.call(fresh, "compute_privately", AGGREGATE).get("isError") is not True
