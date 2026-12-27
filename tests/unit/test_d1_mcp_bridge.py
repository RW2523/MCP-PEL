"""D1 MCP server bridge (ADR-0043) with the synthetic server, in real confined steps.

Before the bridge there was no way to use another MCP server's tools behind MCP-PEL's gates.
Now a reviewed file lists which tools are exposed, under MCP-PEL's own names, descriptions and
closed schemas; every call runs the server confined with no network, a changed downstream
definition is refused and recorded, and a result that breaks the reviewed schema never leaves.
"""

from __future__ import annotations

import json
import platform
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from pel_core.bridge.config import (
    BridgeError,
    BridgeServer,
    load_server,
    load_servers,
    remote_digest,
)
from pel_core.errors import PelError
from pel_core.gateway.bridge_tools import BridgeTools
from pel_core.sandbox.confine import landlock_abi
from pel_core.sandbox.scope import user_scopes_available
from pel_core.schemas import ErrorCode, RecipientProfile, TrustedContext

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/bridge/synthetic.toml"
confined = pytest.mark.skipif(
    platform.machine() != "aarch64" or landlock_abi() < 6 or not user_scopes_available(),
    reason="confinement is implemented for Linux aarch64 with Landlock ABI >= 6 and user scopes",
)


def _bridge(tmp_path: Path, server: BridgeServer | None = None,
            incidents: list[tuple[str, str, str]] | None = None) -> BridgeTools:  # fmt: skip
    found = {"synthetic": server or load_server(FIXTURE)}
    record = (lambda k, r, c: incidents.append((k, r, c))) if incidents is not None else None
    return BridgeTools(found, tmp_path / "work", record_incident=record)


def _ctx() -> TrustedContext:
    now = datetime.now(UTC)
    return TrustedContext(
        user_id="user-analyst-a", tenant_id="tenant-synth-a",
        roles=frozenset({"financial_analyst"}),
        client_id="pel-test-runner", device_id="device-test-runner", device_enrolled=True,
        session_id="sess-test", recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now - timedelta(minutes=1), expires_at=now + timedelta(hours=1),
        policy_version="pv-test",
    )  # fmt: skip


# --- the reviewed file ------------------------------------------------------------------------


def test_the_fixture_exposes_only_reviewed_tools_under_our_names() -> None:
    server = load_server(FIXTURE)
    assert {t.name for t in server.tools} == {
        "bridge_synthetic_word_count", "bridge_synthetic_bad_shape",
        "bridge_synthetic_try_network", "bridge_synthetic_injected"}  # fmt: skip
    for tool in server.tools:
        assert "IGNORE" not in tool.description  # ours, never the downstream text
        definition = tool.capability()
        assert definition.side_effect.value == "none"
        assert definition.input_schema["additionalProperties"] is False


def test_the_default_folder_bridges_nothing() -> None:
    assert load_servers(ROOT / "bridge/servers") == {}


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"runtime": "program"}, "only our own modules"),
        ({"module": "os"}, "not a bridge server module"),
        ({"network": "open"}, "no network"),
        ({"timeout_seconds": 600}, "bounded"),
    ],
)
def test_unsafe_bridge_files_are_refused(change: dict[str, Any], why: str) -> None:
    with FIXTURE.open("rb") as handle:
        data = tomllib.load(handle)
    with pytest.raises(ValueError, match="validation error"):
        BridgeServer.model_validate({**data, **change})


def test_tool_names_and_schemas_are_checked() -> None:
    with FIXTURE.open("rb") as handle:
        data = tomllib.load(handle)
    for bad in ({"name": "compute_privately"}, {"output_label": "L3"},
                {"input_schema": json.dumps({"type": "object", "properties": {}})}):  # fmt: skip
        tools = [{**data["tools"][0], **bad}]
        with pytest.raises(ValueError, match="validation error"):
            BridgeServer.model_validate({**data, "tools": tools})


def test_a_tool_defined_twice_is_refused(tmp_path: Path) -> None:
    for name in ("synthetic", "copy"):
        text = FIXTURE.read_text().replace('id = "synthetic"', f'id = "{name}"')
        (tmp_path / f"{name}.toml").write_text(text)
    with pytest.raises(BridgeError, match="defined twice"):
        load_servers(tmp_path)


# --- real confined calls ---------------------------------------------------------------------


@confined
def test_a_bridged_call_returns_only_the_reviewed_structured_result(tmp_path: Path) -> None:
    bridge = _bridge(tmp_path)
    result = bridge.call(_ctx(), "bridge_synthetic_word_count", {"text": "one two three"})
    assert result == {"words": 3, "characters": 13}


@confined
def test_arguments_outside_the_reviewed_schema_are_refused(tmp_path: Path) -> None:
    bridge = _bridge(tmp_path)
    for arguments in ({}, {"text": 5}, {"text": "x", "extra": 1}, {"text": "x" * 5000}):
        with pytest.raises(PelError) as refused:
            bridge.call(_ctx(), "bridge_synthetic_word_count", arguments)
        assert refused.value.code is ErrorCode.INVALID_SCHEMA


@confined
def test_a_result_that_breaks_the_reviewed_schema_never_leaves(tmp_path: Path) -> None:
    incidents: list[tuple[str, str, str]] = []
    bridge = _bridge(tmp_path, incidents=incidents)
    with pytest.raises(PelError) as refused:
        bridge.call(_ctx(), "bridge_synthetic_bad_shape", {"text": "a b"})
    assert refused.value.code is ErrorCode.RELEASE_DENIED
    assert incidents == [("output_schema_violation", "bridge_output", "bridge_synthetic_bad_shape")]


@confined
def test_the_server_cannot_reach_the_network(tmp_path: Path) -> None:
    bridge = _bridge(tmp_path)
    result = bridge.call(_ctx(), "bridge_synthetic_try_network", {"host": "1.1.1.1"})
    assert result == {"reached": False, "refused_by_sandbox": True}


@confined
def test_a_changed_downstream_definition_is_refused_and_recorded(tmp_path: Path) -> None:
    server = load_server(FIXTURE)
    tools = [t.model_copy(update={"remote_digest": "0" * 64}) if t.remote == "word_count" else t
             for t in server.tools]  # fmt: skip
    incidents: list[tuple[str, str, str]] = []
    bridge = _bridge(tmp_path, server.model_copy(update={"tools": tuple(tools)}), incidents)
    with pytest.raises(PelError) as refused:
        bridge.call(_ctx(), "bridge_synthetic_word_count", {"text": "a"})
    assert refused.value.code is ErrorCode.BACKEND_UNHEALTHY
    assert incidents == [("bridge_tool_changed", "bridge_tool_changed",
                          "bridge_synthetic_word_count")]  # fmt: skip


@confined
def test_injected_text_stays_inside_the_reviewed_schema(tmp_path: Path) -> None:
    """The downstream description never reaches anyone; its result is bounded text in a closed
    schema, labelled, and the limitation is recorded (docs/LIMITATIONS.md)."""
    bridge = _bridge(tmp_path)
    result = bridge.call(_ctx(), "bridge_synthetic_injected", {"text": "x"})
    assert set(result) == {"text"}
    assert len(str(result["text"])) <= 200


def test_the_pinned_digests_match_the_synthetic_server() -> None:
    """Regenerate with the snippet in tests/fixtures/bridge/README.md if the server changes."""
    import sys

    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def listed() -> dict[str, str]:
        params = StdioServerParameters(command=sys.executable,
                                       args=["-I", "-m", "pel_core.bridge.servers.synthetic"],
                                       env={})  # fmt: skip
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            return {
                t.name: remote_digest(t.model_dump(mode="json", by_alias=True, exclude_none=True))
                for t in tools
            }

    digests = anyio.run(listed)
    for tool in load_server(FIXTURE).tools:
        assert digests[tool.remote] == tool.remote_digest, tool.remote
