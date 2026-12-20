"""P3.2: job tools over real HTTP with real Keycloak tokens, reauthorized on every call."""

from __future__ import annotations

import secrets
import time
from typing import Any

import pytest

from tests.services.conftest import LiveReal, Tokens

pytestmark = pytest.mark.services
JOB_TOOLS = ["submit_mock_task", "get_job_status", "cancel_job", "get_job_result"]


def wait_for(
    live: LiveReal, token: str, job_id: str, states: set[str], timeout: float = 20
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        status = live.call(token, "get_job_status", {"job_id": job_id})["structuredContent"]
        if status.get("state") in states:
            return dict(status)
        assert time.monotonic() < deadline, status
        time.sleep(0.05)


def test_job_tools_are_listed_only_for_permitted_people(
    live_real: LiveReal, tokens: Tokens
) -> None:
    def names(token: str) -> list[str]:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        return [t["name"] for t in live_real.post(body, token).json()["result"]["tools"]]

    analyst = names(tokens.password("pel-test-runner", "analyst-a"))
    assert set(JOB_TOOLS) <= set(analyst)
    agent = names(tokens.agent())
    assert not set(JOB_TOOLS) & set(agent)
    unenrolled = names(tokens.password("pel-unenrolled", "analyst-a"))
    assert unenrolled == []


def test_submit_poll_and_read_a_result(live_real: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    submitted = live_real.call(token, "submit_mock_task", {"duration_ms": 100, "value": 4242})
    assert submitted["isError"] is False
    job_id = submitted["structuredContent"]["job_id"]
    early = live_real.call(token, "get_job_result", {"job_id": job_id})["structuredContent"]
    assert early.get("code") in ("RESOURCE_QUEUED", None)
    wait_for(live_real, token, job_id, {"succeeded"})
    result = live_real.call(token, "get_job_result", {"job_id": job_id})
    assert result["structuredContent"] == {
        "job_id": job_id,
        "state": "succeeded",
        "result": {"value": 4242},
    }


def test_another_persons_job_looks_like_no_job(live_real: LiveReal, tokens: Tokens) -> None:
    owner = tokens.password("pel-test-runner", "analyst-a")
    job_id = live_real.call(owner, "submit_mock_task", {"duration_ms": 50, "value": 1})[
        "structuredContent"
    ]["job_id"]
    missing = "job-" + secrets.token_hex(16)
    for intruder in (
        tokens.password("pel-test-runner", "employee-a"),
        tokens.password("pel-test-runner-b", "analyst-b"),
        tokens.password("pel-test-runner", "hr-admin-a"),
    ):
        for tool in ("get_job_status", "cancel_job", "get_job_result"):
            theirs = live_real.call(intruder, tool, {"job_id": job_id})
            nobodys = live_real.call(intruder, tool, {"job_id": missing})
            assert theirs == nobodys
            assert theirs["structuredContent"]["code"] == "POLICY_DENIED"
    assert wait_for(live_real, owner, job_id, {"succeeded"})["state"] == "succeeded"


def test_cancel_a_running_job(live_real: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    job_id = live_real.call(token, "submit_mock_task", {"duration_ms": 30000, "value": 9})[
        "structuredContent"
    ]["job_id"]
    wait_for(live_real, token, job_id, {"running"})
    started = time.monotonic()
    requested = live_real.call(token, "cancel_job", {"job_id": job_id})["structuredContent"]
    assert requested["state"] in ("cancel_requested", "canceled")
    wait_for(live_real, token, job_id, {"canceled"})
    assert time.monotonic() - started < 10
    assert (
        live_real.call(token, "get_job_result", {"job_id": job_id})["structuredContent"]["code"]
        == "CANCELED"
    )


def test_idempotency_keys(live_real: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    key = f"key-{secrets.token_hex(6)}"
    first = live_real.call(
        token, "submit_mock_task", {"duration_ms": 50, "value": 5, "idempotency_key": key}
    )
    again = live_real.call(
        token, "submit_mock_task", {"duration_ms": 50, "value": 5, "idempotency_key": key}
    )
    assert first["structuredContent"]["job_id"] == again["structuredContent"]["job_id"]
    clash = live_real.call(
        token, "submit_mock_task", {"duration_ms": 50, "value": 6, "idempotency_key": key}
    )
    assert clash["structuredContent"]["code"] == "INVALID_SCHEMA"
    other_user = tokens.password("pel-test-runner", "employee-a")
    theirs = live_real.call(
        other_user, "submit_mock_task", {"duration_ms": 50, "value": 5, "idempotency_key": key}
    )
    assert theirs["structuredContent"]["job_id"] != first["structuredContent"]["job_id"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("get_job_status", {"job_id": "job-1"}),
        ("get_job_status", {"job_id": "../../etc/passwd"}),
        ("get_job_status", {"job_id": "job-" + "0" * 32, "tenant_id": "tenant-synth-b"}),
        ("submit_mock_task", {"duration_ms": 0, "value": 1}),
        ("submit_mock_task", {"duration_ms": 10, "value": 1, "capability": "run_sql"}),
        ("submit_mock_task", {"duration_ms": 10, "value": 1, "idempotency_key": "x"}),
    ],
)
def test_job_tool_arguments_are_validated(
    live_real: LiveReal, tokens: Tokens, tool: str, arguments: dict[str, Any]
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    assert live_real.call(token, tool, arguments)["structuredContent"]["code"] == "INVALID_SCHEMA"


def test_a_delegated_agent_cannot_use_job_tools(live_real: LiveReal, tokens: Tokens) -> None:
    agent = tokens.agent()
    for tool in JOB_TOOLS:
        arguments: dict[str, Any] = (
            {"duration_ms": 10, "value": 1}
            if tool == "submit_mock_task"
            else {"job_id": "job-" + "0" * 32}
        )
        assert (
            live_real.call(agent, tool, arguments)["structuredContent"]["code"] == "POLICY_DENIED"
        )
