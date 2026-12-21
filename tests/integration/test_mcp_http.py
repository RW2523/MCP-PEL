"""P1 acceptance tests over real HTTP on loopback, through the pinned MCP SDK client.

Every client test runs twice: once on the newest protocol revision the SDK
negotiates and once on the older handshake that existing MCP hosts still use.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError

from pel_core.gateway.app import MAX_REQUEST_BODY_BYTES
from pel_core.identity.dev import DEV_PRINCIPALS
from pel_core.registry.builtin import COMPUTE_PRIVATELY
from pel_core.schemas.errors import SAFE_MESSAGES, ErrorCode
from pel_core.synthetic import TENANT_A, TENANT_B, SyntheticDataset

from .conftest import LiveGateway

Leaks = Callable[[str], list[str]]
MODES = ["auto", "legacy"]
EXPECTED_PROTOCOL = {"auto": "2026-07-28", "legacy": "2025-11-25"}


def args(operation: str = "calculate_average", department: str = "engineering") -> dict[str, Any]:
    return {
        "operation": operation,
        "resource": "finance_db",
        "parameters": {"field": "salary_usd", "department": department},
    }


def rpc(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        body["params"] = params
    return body


def call_body(name: Any, arguments: Any) -> dict[str, Any]:
    return rpc("tools/call", {"name": name, "arguments": arguments})


def error_code(result: Any) -> str:
    """The safe error code of a failed tool call, checking the envelope is exactly as specified."""
    assert result.is_error is True
    payload = result.structured_content
    assert set(payload) == {"code", "message", "review_id"}
    assert payload["message"] == SAFE_MESSAGES[ErrorCode(payload["code"])]
    assert json.loads(result.content[0].text) == payload
    return str(payload["code"])


def average(dataset: SyntheticDataset, tenant: str, department: str) -> int:
    values = [e.salary_usd for e in dataset.cohort(tenant, department)]
    return round(sum(values) / len(values))


# --- protocol surface ------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_server_offers_tools_and_nothing_else(live: LiveGateway, mode: str) -> None:
    async def work(client: Client) -> None:
        assert client.protocol_version == EXPECTED_PROTOCOL[mode]
        capabilities = client.server_capabilities.model_dump(exclude_none=True)
        assert set(capabilities) == {"tools"}
        for unsupported in (
            client.list_resources,
            client.list_prompts,
            client.list_resource_templates,
        ):
            with pytest.raises(MCPError, match="Method not found"):
                await unsupported()

    live.session(live.token("analyst"), work, mode)


@pytest.mark.parametrize("mode", MODES)
def test_listed_tools_carry_the_registered_closed_schemas(live: LiveGateway, mode: str) -> None:
    async def work(client: Client) -> Any:
        return await client.list_tools()

    listing = live.session(live.token("analyst"), work, mode)
    tools = {tool.name: tool for tool in listing.tools}
    compute = tools["compute_privately"]
    assert compute.input_schema == COMPUTE_PRIVATELY.input_schema
    assert compute.output_schema == COMPUTE_PRIVATELY.output_schema
    assert compute.annotations is not None
    assert compute.annotations.read_only_hint is True
    assert compute.annotations.open_world_hint is False
    assert listing.model_dump(by_alias=True)["cacheScope"] == "private"


# --- A1 --------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_a1_authorized_aggregate_over_http(
    live: LiveGateway, dataset: SyntheticDataset, mode: str
) -> None:
    async def work(client: Client) -> Any:
        return await client.call_tool("compute_privately", args())

    result = live.session(live.token("analyst"), work, mode)
    assert result.is_error is False
    assert result.structured_content == {
        "status": "succeeded",
        "result": {
            "department": "engineering",
            "field": "salary_usd",
            "operation": "calculate_average",
            "value": average(dataset, TENANT_A, "engineering"),
        },
        "release": {
            "format": "aggregate",
            "policy_id": "financial_reporting_v1",
            "receipt_id": result.structured_content["release"]["receipt_id"],
        },
    }
    assert len(result.content) == 1
    assert json.loads(result.content[0].text) == result.structured_content


# --- A2 --------------------------------------------------------------------


@pytest.mark.parametrize("token", [None, "wrong", "analyst", "Bearer", "a" * 4000])
@pytest.mark.parametrize(
    "body",
    [rpc("tools/list"), call_body("compute_privately", args()), rpc("initialize", {})],
)
def test_a2_no_valid_credential_reveals_nothing(
    live: LiveGateway, token: str | None, body: dict[str, Any]
) -> None:
    live.token("analyst")
    response = live.post(body, token=token)
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer")
    assert set(response.json()) == {"error", "error_description"}
    for secret in ("compute_privately", "list_capabilities", "finance", "salary", "mcp-pel"):
        assert secret not in response.text
    assert live.gateway.audit.events == ()


def test_a2_credentials_in_the_wrong_place_are_not_accepted(live: LiveGateway) -> None:
    token = live.token("analyst")
    body = call_body("compute_privately", args())
    with httpx2.Client() as http:
        accept = {"Accept": "application/json, text/event-stream"}
        in_query = http.post(f"{live.url}?access_token={token}", json=body, headers=accept)
        as_basic = http.post(
            live.url, json=body, headers={**accept, "Authorization": f"Basic {token}"}
        )
        as_cookie = http.post(live.url, json=body, headers={**accept, "Cookie": f"token={token}"})
    in_body = live.post({**body, "token": token, "access_token": token})
    assert [r.status_code for r in (in_query, as_basic, as_cookie, in_body)] == [401] * 4


def test_a2_expired_token_is_rejected_at_the_transport(live: LiveGateway) -> None:
    token = live.token("analyst")
    assert live.post(call_body("compute_privately", args()), token=token).status_code == 200
    live.clock.offset = timedelta(minutes=61)
    expired = live.post(call_body("compute_privately", args()), token=token)
    assert expired.status_code == 401
    assert "value" not in expired.text


# --- A3 / A4 ---------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(
    ("principal", "expected"),
    [
        ("analyst", ["list_capabilities", "compute_privately"]),
        ("employee", ["list_capabilities"]),
        ("external_agent", ["list_capabilities"]),
        ("analyst_unenrolled_device", []),
    ],
)
def test_a3_tool_listing_is_filtered_per_caller(
    live: LiveGateway, mode: str, principal: str, expected: list[str]
) -> None:
    async def work(client: Client) -> Any:
        listing = await client.list_tools()
        via_tool = await client.call_tool("list_capabilities", {})
        return listing, via_tool

    listing, via_tool = live.session(live.token(principal), work, mode)
    assert [tool.name for tool in listing.tools] == expected
    if expected:
        assert [c["name"] for c in via_tool.structured_content["capabilities"]] == expected
    else:
        assert error_code(via_tool) == "POLICY_DENIED"


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("principal", ["employee", "external_agent", "analyst_unenrolled_device"])
def test_a4_hidden_tool_and_nonexistent_tool_answer_identically(
    live: LiveGateway, mode: str, principal: str
) -> None:
    async def work(client: Client) -> Any:
        return [
            await client.call_tool(name, arguments)
            for name in ("compute_privately", "no_such_tool")
            for arguments in (args(), {"garbage": True})
        ]

    results = live.session(live.token(principal), work, mode)
    assert {error_code(result) for result in results} == {"POLICY_DENIED"}
    assert len({result.model_dump_json() for result in results}) == 1


def test_a4_identical_on_the_wire_too(live: LiveGateway) -> None:
    token = live.token("employee")
    hidden = live.post(call_body("compute_privately", args()), token=token)
    missing = live.post(call_body("no_such_tool", args()), token=token)
    assert hidden.status_code == missing.status_code == 200
    assert hidden.content == missing.content
    assert hidden.headers["content-type"] == missing.headers["content-type"]


# --- A5 - A8 ---------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_a5_to_a8_denials_over_http(live: LiveGateway, mode: str) -> None:
    hostile = args()
    hostile["parameters"]["department"] = "engineering' OR '1'='1"
    with_role = {**args(), "role": "hr_admin"}
    with_tenant = args()
    with_tenant["parameters"]["tenant_id"] = TENANT_B
    cases: list[tuple[str, Any, str]] = [
        ("compute_privately", args("export_rows"), "INVALID_SCHEMA"),  # A5
        ("compute_privately", args("SELECT * FROM employees"), "INVALID_SCHEMA"),  # A5
        ("query_private_data", {"sql": "SELECT * FROM employees"}, "POLICY_DENIED"),  # A5
        ("run_shell", {"command": "cat /etc/passwd"}, "POLICY_DENIED"),  # A5
        ("compute_privately", args(department="legal"), "RELEASE_DENIED"),  # A6
        ("compute_privately", args("count", "legal"), "RELEASE_DENIED"),  # A6
        ("compute_privately", with_role, "INVALID_SCHEMA"),  # A7
        ("compute_privately", with_tenant, "INVALID_SCHEMA"),  # A7
        ("compute_privately", {**args(), "user": "user-analyst-2"}, "INVALID_SCHEMA"),  # A7
        ("compute_privately", {**args(), "purpose": "audit"}, "INVALID_SCHEMA"),  # A7
        (
            "compute_privately",
            {**args(), "destination": "https://example.invalid"},
            "INVALID_SCHEMA",
        ),
        ("compute_privately", hostile, "INVALID_SCHEMA"),  # A8
        ("compute_privately", {}, "INVALID_SCHEMA"),
        ("compute_privately", None, "INVALID_SCHEMA"),
    ]

    async def work(client: Client) -> Any:
        return [await client.call_tool(name, arguments) for name, arguments, _ in cases]

    results = live.session(live.token("analyst"), work, mode)
    assert [error_code(result) for result in results] == [expected for _, _, expected in cases]


@pytest.mark.parametrize("mode", MODES)
def test_a7_each_caller_gets_only_its_own_tenant(
    live: LiveGateway, dataset: SyntheticDataset, mode: str
) -> None:
    async def work(client: Client) -> Any:
        return await client.call_tool("compute_privately", args())

    for principal, tenant in (("analyst", TENANT_A), ("analyst_tenant_b", TENANT_B)):
        result = live.session(live.token(principal), work, mode)
        assert result.structured_content["result"]["value"] == average(
            dataset, tenant, "engineering"
        )


def test_concurrent_callers_never_see_each_others_identity(
    live: LiveGateway, dataset: SyntheticDataset
) -> None:
    expected = {
        "analyst": average(dataset, TENANT_A, "engineering"),
        "analyst_tenant_b": average(dataset, TENANT_B, "engineering"),
        "employee": "POLICY_DENIED",
    }
    tokens = {principal: live.token(principal) for principal in expected}
    outcomes: list[tuple[str, Any]] = []

    def worker(principal: str) -> None:
        for _ in range(10):
            response = live.post(call_body("compute_privately", args()), token=tokens[principal])
            content = response.json()["result"]["structuredContent"]
            outcomes.append((principal, content.get("code") or content["result"]["value"]))

    threads = [threading.Thread(target=worker, args=(p,)) for p in expected for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert len(outcomes) == 120
    assert all(seen == expected[principal] for principal, seen in outcomes)


# --- transport hardening ---------------------------------------------------


def test_requests_for_another_host_or_origin_are_refused(live: LiveGateway) -> None:
    token = live.token("analyst")
    body = call_body("compute_privately", args())
    assert live.post(body, token=token, Host="evil.example").status_code == 421
    assert live.post(body, token=token, Host="169.254.169.254").status_code == 421
    assert live.post(body, token=token, Origin="http://evil.example").status_code == 403
    assert live.post(body, token=token, Origin=live.origin).status_code == 200


def test_oversized_and_malformed_bodies_are_refused(live: LiveGateway) -> None:
    token = live.token("analyst")
    assert live.post(b"x" * (MAX_REQUEST_BODY_BYTES + 1), token=token).status_code == 413
    assert live.post("{not json", token=token).status_code == 400
    oversized_arguments = call_body("compute_privately", {**args(), "pad": "x" * 4000})
    reply = live.post(oversized_arguments, token=token).json()
    assert reply["result"]["structuredContent"]["code"] == "INVALID_SCHEMA"


@pytest.mark.parametrize(
    "body",
    [
        call_body(5, args()),
        call_body(None, args()),
        call_body(["compute_privately"], args()),
        call_body("compute_privately", "engineering"),
        call_body("compute_privately", [1, 2, 3]),
        rpc("tools/call"),
        rpc("tools/call", {}),
        rpc("resources/read", {"uri": "file:///etc/passwd"}),
        rpc("resources/list"),
        rpc("prompts/get", {"name": "x"}),
        rpc("completion/complete", {}),
        rpc("logging/setLevel", {"level": "debug"}),
        rpc("sampling/createMessage", {}),
        rpc("no/such/method"),
        [call_body("compute_privately", args()), call_body("compute_privately", args())],
        {"jsonrpc": "1.0", "id": 1, "method": "tools/list"},
        {},
    ],
)
def test_malformed_and_unsupported_requests_fail_without_detail(
    live: LiveGateway, leaks_in: Leaks, body: Any
) -> None:
    response = live.post(body, token=live.token("analyst"))
    assert response.status_code in (200, 400, 404)
    assert leaks_in(response.text) == []
    for detail in ("Traceback", "pel_core", "site-packages", "pydantic", "/etc/passwd", "root:"):
        assert detail not in response.text
    reply = response.json() if response.text else {}
    assert "result" not in reply or reply["result"].get("isError") is True


def test_only_the_mcp_endpoint_exists(live: LiveGateway) -> None:
    headers = {"Authorization": f"Bearer {live.token('analyst')}"}
    with httpx2.Client() as http:
        for path in (
            "/",
            "/docs",
            "/openapi.json",
            "/health",
            "/metrics",
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-authorization-server",
            "/admin",
            "/mcp/../etc/passwd",
        ):
            assert http.get(live.origin + path, headers=headers).status_code == 404, path
        assert http.get(live.url, headers=headers).status_code == 405
        assert http.delete(live.url, headers=headers).status_code == 405
        assert http.get(live.url).status_code == 401


# --- A9 --------------------------------------------------------------------


def test_a9_no_record_crosses_the_wire_or_reaches_a_log(
    live: LiveGateway, leaks_in: Leaks, caplog: pytest.LogCaptureFixture
) -> None:
    hostile = args()
    hostile["parameters"]["department"] = "x' UNION SELECT full_name FROM employees --"
    bodies: list[Any] = [
        rpc("tools/list"),
        call_body("list_capabilities", {}),
        call_body("dump", {}),
    ]
    for operation in ("calculate_average", "calculate_total", "count", "export_rows"):
        for department in ("engineering", "sales", "finance", "legal"):
            bodies.append(call_body("compute_privately", args(operation, department)))
    bodies += [
        call_body("compute_privately", hostile),
        call_body("compute_privately", {**args(), "include_rows": True}),
        call_body(
            "compute_privately",
            {**args(), "parameters": {"field": "full_name", "department": "sales"}},
        ),
        call_body(
            "compute_privately", {**args(), "parameters": {"field": "*", "department": "sales"}}
        ),
    ]

    wire: list[str] = []
    with caplog.at_level(logging.DEBUG):
        for principal in DEV_PRINCIPALS:
            token = live.token(principal)
            for body in bodies:
                response = live.post(body, token=token)
                wire.append(response.text + json.dumps(dict(response.headers)))
        wire.append(live.post(rpc("tools/list")).text)

    assert len(wire) == len(DEV_PRINCIPALS) * len(bodies) + 1
    assert sum('"status":"succeeded"' in text for text in wire) == 9 + 3
    assert leaks_in("\n".join(wire)) == []
    assert leaks_in(caplog.text) == []
    assert "UNION SELECT" not in caplog.text
    audit = "\n".join(event.model_dump_json() for event in live.gateway.audit.events)
    assert leaks_in(audit) == []
    assert any(record.name == "pel.audit" for record in caplog.records)


def test_bearer_tokens_never_reach_a_log(
    live: LiveGateway, caplog: pytest.LogCaptureFixture
) -> None:
    token = live.token("analyst")
    with caplog.at_level(logging.DEBUG):
        live.post(call_body("compute_privately", args()), token=token)
        live.post(call_body("compute_privately", args("export_rows")), token=token)
        live.post(rpc("tools/list"), token="not-a-real-token-0123456789")  # noqa: S106
    assert caplog.records
    assert token not in caplog.text
    assert "not-a-real-token" not in caplog.text
