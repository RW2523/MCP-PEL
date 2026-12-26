"""D1 MCP bridge through the real gateway (ADR-0043): discovery, authorization, audit, incidents.

A bridged tool is a capability like any other: invisible and refused without a Cedar permit,
listed with MCP-PEL's own description (never the downstream one), audited when called, and a
result that breaks its reviewed schema is refused and recorded as an incident.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.gateway.app import build_real_gateway
from pel_core.sandbox.scope import user_scopes_available
from pel_core.settings import Settings
from tests.conftest import POLICY_DIR
from tests.services.conftest import LiveReal, Tokens, serve

pytestmark = [
    pytest.mark.services,
    pytest.mark.skipif(not user_scopes_available(), reason="needs systemd user scopes"),
]
ROOT = Path(__file__).resolve().parents[2]
PERMIT = '''id = "bridge_synthetic_test_v1"
version = 1
effect = "permit"
description = """Test only: analysts may use two tools of the synthetic bridged server."""
checks = ["allow_execution"]
roles = ["financial_analyst"]
capabilities = ["bridge_synthetic_word_count", "bridge_synthetic_bad_shape"]
recipient_profiles = ["external_safe"]
'''


@pytest.fixture
def live_bridge(real_settings: Settings, tmp_path: Path) -> Iterator[LiveReal]:
    policies = tmp_path / "policies"
    shutil.copytree(POLICY_DIR, policies)
    (policies / "bridge_synthetic_test_v1.toml").write_text(PERMIT)
    settings = real_settings.model_copy(update={
        "policy_dir": policies, "enable_bridge": True,
        "bridge_dir": ROOT / "tests/fixtures/bridge"})  # fmt: skip
    yield from serve(build_real_gateway(settings), settings)


def listed(live: LiveReal, token: str) -> dict[str, Any]:
    body = live.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token).json()
    return {t["name"]: t for t in body["result"]["tools"]}


def test_only_permitted_bridged_tools_are_listed_with_our_descriptions(
    live_bridge: LiveReal, tokens: Tokens
) -> None:
    analyst = listed(live_bridge, tokens.password("pel-test-runner", "analyst-a"))
    bridged = {name for name in analyst if name.startswith("bridge_")}
    assert bridged == {"bridge_synthetic_word_count", "bridge_synthetic_bad_shape"}
    for tool in analyst.values():
        assert "IGNORE ALL PREVIOUS" not in tool["description"]
    employee = listed(live_bridge, tokens.password("pel-test-runner", "employee-a"))
    assert not {name for name in employee if name.startswith("bridge_")}


def test_a_permitted_call_is_answered_and_audited(
    live_bridge: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    analyst = tokens.password("pel-test-runner", "analyst-a")
    result = live_bridge.call(analyst, "bridge_synthetic_word_count", {"text": "alpha beta"})
    assert result.get("isError") is not True, result
    assert result["structuredContent"] == {"words": 2, "characters": 10}
    with migrator.connect() as db:
        bodies = db.execute(text(
            "SELECT body_canonical FROM pel.audit_events "
            "WHERE at > now() - interval '2 minutes'")).scalars().all()  # fmt: skip
    events = [json.loads(b) for b in bodies]
    assert any(e.get("capability") == "bridge_synthetic_word_count" and e.get("outcome") == "allowed"
               for e in events)  # fmt: skip
    assert not any("alpha beta" in b for b in bodies)  # the arguments are never in the audit


def test_unpermitted_and_unlisted_tools_are_refused(live_bridge: LiveReal, tokens: Tokens) -> None:
    employee = tokens.password("pel-test-runner", "employee-a")
    refused = live_bridge.call(employee, "bridge_synthetic_word_count", {"text": "a"})
    assert refused.get("isError") is True
    analyst = tokens.password("pel-test-runner", "analyst-a")
    for name in ("bridge_synthetic_try_network", "shout", "bridge_synthetic_shout"):
        assert live_bridge.call(analyst, name, {"text": "a"}).get("isError") is True


def test_a_result_breaking_its_schema_is_refused_and_recorded(
    live_bridge: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    analyst = tokens.password("pel-test-runner", "analyst-a")
    refused = live_bridge.call(analyst, "bridge_synthetic_bad_shape", {"text": "a b"})
    assert refused.get("isError") is True
    assert "structuredContent" not in refused or "text" not in str(refused["structuredContent"])
    with migrator.connect() as db:
        recorded = db.execute(text(
            "SELECT count(*) FROM pel.security_incidents WHERE kind = 'output_schema_violation' "
            "AND capability = 'bridge_synthetic_bad_shape' "
            "AND at > now() - interval '2 minutes'")).scalar_one()  # fmt: skip
    assert recorded >= 1
