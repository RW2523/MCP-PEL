"""A10 and A11: the gateway as a real operating-system process.

The server runs as ``python -m pel_core.gateway`` in its own process; this test
process is the client. Nothing is shared between them except loopback HTTP and
the owner-only token file.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.identity.dev import DEV_PRINCIPALS
from pel_core.synthetic import TENANT_A, SyntheticDataset

Leaks = Callable[[str], list[str]]
COMMAND = [sys.executable, "-m", "pel_core.gateway"]
TEST_MODE = {
    "PEL_MODE": "test",
    "PEL_ENABLE_TEST_IDENTITY": "true",
    "PEL_ENABLE_MOCK_ADAPTERS": "true",
}


def base_env(tmp_path: Path, port: int, **overrides: str) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("PEL_")}
    env["PEL_PORT"] = str(port)
    env["PEL_DEV_TOKEN_FILE"] = str(tmp_path / "run" / "dev-tokens.json")
    env["PEL_POLICY_DIR"] = str(Path(__file__).resolve().parents[2] / "policies")
    # Real mode must fail closed here: the receipt key it needs does not exist.
    env["PEL_RECEIPT_KEY_FILE"] = str(tmp_path / "missing" / "receipt-ed25519.pem")
    env.update(overrides)
    return env


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def is_listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def call(url: str, token: str | None, name: str, arguments: Any) -> httpx2.Response:
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    with httpx2.Client() as http:
        return http.post(url, json=body, headers=headers)


def args(operation: str = "calculate_average", department: str = "engineering") -> dict[str, Any]:
    return {
        "operation": operation,
        "resource": "finance_db",
        "parameters": {"field": "salary_usd", "department": department},
    }


@dataclass
class RunningGateway:
    process: subprocess.Popen[str]
    port: int
    token_file: Path
    log_file: Path
    url: str
    tokens: dict[str, str]

    def stop(self) -> str:
        """Ask the process to stop the way an operator would (Ctrl-C) and return its log."""
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        return self.log_file.read_text()


@pytest.fixture
def running(tmp_path: Path) -> Iterator[RunningGateway]:
    port = free_port()
    env = base_env(tmp_path, port, **TEST_MODE)
    token_file = Path(env["PEL_DEV_TOKEN_FILE"])
    log_file = tmp_path / "gateway.log"
    with log_file.open("w") as log:
        process = subprocess.Popen(  # noqa: S603 - fixed argv, our own module
            COMMAND, env=env, stdout=log, stderr=subprocess.STDOUT, text=True, cwd=tmp_path
        )
    try:
        deadline = time.monotonic() + 30
        while not (token_file.exists() and is_listening(port)):
            if process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"gateway did not start:\n{log_file.read_text()}")
            time.sleep(0.05)
        published = json.loads(token_file.read_text())
        gateway = RunningGateway(
            process=process,
            port=port,
            token_file=token_file,
            log_file=log_file,
            url=published["url"],
            tokens=published["tokens"],
        )
        yield gateway
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


# --- A11 -------------------------------------------------------------------


def test_a11_allow_and_deny_against_a_separate_server_process(
    running: RunningGateway, dataset: SyntheticDataset, leaks_in: Leaks
) -> None:
    assert running.url == f"http://127.0.0.1:{running.port}/mcp"
    assert set(running.tokens) == set(DEV_PRINCIPALS)

    values = [e.salary_usd for e in dataset.cohort(TENANT_A, "engineering")]
    allowed = call(running.url, running.tokens["analyst"], "compute_privately", args())
    assert allowed.status_code == 200
    content = allowed.json()["result"]["structuredContent"]
    assert content["result"]["value"] == round(sum(values) / len(values))
    assert content["release"] == {
        "format": "aggregate",
        "policy_id": "financial_reporting_v1",
        "receipt_id": content["release"]["receipt_id"],
    }

    def code(token_of: str, name: str, arguments: Any) -> str:
        reply = call(running.url, running.tokens[token_of], name, arguments).json()
        assert reply["result"]["isError"] is True
        return str(reply["result"]["structuredContent"]["code"])

    assert call(running.url, None, "compute_privately", args()).status_code == 401
    assert call(running.url, "guess", "compute_privately", args()).status_code == 401
    assert code("employee", "compute_privately", args()) == "POLICY_DENIED"
    assert code("external_agent", "compute_privately", args()) == "POLICY_DENIED"
    assert code("analyst", "query_private_data", {"sql": "SELECT *"}) == "POLICY_DENIED"
    assert code("analyst", "compute_privately", args("export_rows")) == "INVALID_SCHEMA"
    assert code("analyst", "compute_privately", {**args(), "role": "hr_admin"}) == "INVALID_SCHEMA"
    assert code("analyst", "compute_privately", args(department="legal")) == "RELEASE_DENIED"

    log = running.stop()
    assert running.process.returncode == 0
    assert leaks_in(log) == []
    for token in running.tokens.values():
        assert token not in log
    audit_lines = [
        json.loads(line.split(" ", 1)[1])
        for line in log.splitlines()
        if line.startswith("pel.audit ")
    ]
    assert [(e["outcome"], e.get("error_code")) for e in audit_lines] == [
        ("allowed", None),
        ("denied", "POLICY_DENIED"),
        ("denied", "POLICY_DENIED"),
        ("denied", "POLICY_DENIED"),
        ("denied", "INVALID_SCHEMA"),
        ("denied", "INVALID_SCHEMA"),
        ("denied", "RELEASE_DENIED"),
    ]
    assert all("arguments" not in e and "result" not in e for e in audit_lines)


def test_a11_process_listens_on_loopback_only(running: RunningGateway) -> None:
    listing = subprocess.run(  # noqa: S603 - fixed argv
        ["/usr/bin/ss", "-ltnH", f"sport = :{running.port}"],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    ).stdout.split("\n")
    local_addresses = [line.split()[3] for line in listing if line.strip()]
    assert local_addresses == [f"127.0.0.1:{running.port}"]


def test_token_file_is_owner_only_and_removed_on_exit(running: RunningGateway) -> None:
    mode = stat.S_IMODE(running.token_file.stat().st_mode)
    assert mode == 0o600
    assert json.loads(running.token_file.read_text())["valid_minutes"] == 60
    running.stop()
    assert not running.token_file.exists()
    assert not is_listening(running.port)


def test_tokens_do_not_survive_a_restart(running: RunningGateway, tmp_path: Path) -> None:
    old = running.tokens["analyst"]
    running.stop()
    env = base_env(tmp_path, running.port, **TEST_MODE)
    with (tmp_path / "second.log").open("w") as log:
        second = subprocess.Popen(  # noqa: S603 - fixed argv, our own module
            COMMAND, env=env, stdout=log, stderr=subprocess.STDOUT, text=True, cwd=tmp_path
        )
    try:
        deadline = time.monotonic() + 30
        while not (running.token_file.exists() and is_listening(running.port)):
            assert second.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert call(running.url, old, "compute_privately", args()).status_code == 401
        fresh = json.loads(running.token_file.read_text())["tokens"]["analyst"]
        assert call(running.url, fresh, "compute_privately", args()).status_code == 200
    finally:
        second.send_signal(signal.SIGINT)
        second.wait(timeout=15)


# --- A10 -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, "refusing to start"),
        ({"PEL_MODE": "real"}, "refusing to start"),
        ({"PEL_MODE": "real", "PEL_ENABLE_TEST_IDENTITY": "true"}, "refusing to start"),
        ({"PEL_MODE": "real", "PEL_ENABLE_MOCK_ADAPTERS": "true"}, "refusing to start"),
        (
            {"PEL_ENABLE_TEST_IDENTITY": "true", "PEL_ENABLE_MOCK_ADAPTERS": "true"},
            "refusing to start",
        ),
        ({"PEL_MODE": "test"}, "refusing to start"),
        ({"PEL_MODE": "test", "PEL_ENABLE_TEST_IDENTITY": "true"}, "refusing to start"),
        ({"PEL_MODE": "test", "PEL_ENABLE_MOCK_ADAPTERS": "true"}, "refusing to start"),
        ({"PEL_MODE": "production"}, "invalid settings"),
        ({**TEST_MODE, "PEL_PORT": "80"}, "invalid settings"),
        ({**TEST_MODE, "PEL_HOST": "0.0.0.0"}, "invalid settings"),  # noqa: S104
    ],
)
def test_a10_gateway_refuses_to_start_without_a_complete_test_configuration(
    tmp_path: Path, settings: dict[str, str], expected: str
) -> None:
    port = free_port()
    env = base_env(tmp_path, port)
    env.update(settings)
    finished = subprocess.run(  # noqa: S603 - fixed argv, our own module
        COMMAND, env=env, capture_output=True, text=True, timeout=30, cwd=tmp_path, check=False
    )
    assert finished.returncode == 2
    assert expected in finished.stderr
    assert finished.stdout == ""
    assert not Path(env["PEL_DEV_TOKEN_FILE"]).exists()
    assert not is_listening(port)
