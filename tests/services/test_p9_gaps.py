"""P9: service tests for cases the security-family survey found uncovered or partly covered
(docs/SECURITY_TESTS.md): encrypted backup recovery, viewer idle expiry, the policy playground
against real decisions, and prompts and model output kept out of logs."""

from __future__ import annotations

import importlib.util
import logging
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pel_core.console.server import ConsoleServer, build_console
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, new_grant
from tests.services.test_p8_console import Browser
from tests.services.test_p8_viewer import Person

pytestmark = pytest.mark.services

ROOT = Path(__file__).resolve().parents[2]
pytest_plugins = ["tests.services.test_p45_ask", "tests.services.test_p8_viewer"]


def backup_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("backup_tool", ROOT / "tools" / "backup.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_an_encrypted_backup_restores_and_verifies_and_tampering_is_refused(
    real_settings: Settings, tmp_path: Path
) -> None:
    tool = backup_tool()
    path = tool.backup(real_settings)
    try:
        assert path.stat().st_mode & 0o777 == 0o600
        keys = [real_settings.receipt_key_file.with_suffix(".pub.pem")]
        assert tool.drill(real_settings, path, keys) == 0  # restored, chain and receipts verified
        tampered = tmp_path / "tampered.pelbak"
        data = bytearray(path.read_bytes())
        data[len(data) // 2] ^= 1
        tampered.write_bytes(bytes(data))
        with pytest.raises(SystemExit, match="cannot decrypt"):
            tool.drill(real_settings, tampered, keys)
        other_key = real_settings.model_copy(update={"secrets_dir": tmp_path / "secrets"})
        (tmp_path / "secrets").mkdir(mode=0o700)
        with pytest.raises(SystemExit, match="cannot decrypt"):
            tool.drill(other_key, path, keys)
    finally:
        path.unlink(missing_ok=True)


def test_an_idle_viewer_session_is_refused(
    live_viewer: LiveReal, identities: dict[str, Any]
) -> None:
    person = Person(live_viewer, identities, "analyst-a")
    assert person.session is not None
    assert person.get("/api/artifacts").status_code == 200
    person.session.last_seen -= 16 * 60
    assert person.get("/api/artifacts").status_code == 401
    assert person.get("/api/session").status_code == 401


@pytest.fixture(scope="module")
def console(real_settings: Settings) -> Iterator[ConsoleServer]:
    built = build_console(real_settings, static_dir=None)
    yield built
    built.close()


def test_the_playground_agrees_with_what_the_gateway_really_shows(
    live_real: LiveReal, console: ConsoleServer, tokens: Tokens, identities: dict[str, Any],
    migrator: Any,
) -> None:  # fmt: skip
    new_grant(migrator, "user-analyst-a")
    operator = Browser(console, identities, "operator-a")
    people = {  # roles and purpose as the registry gives them to the gateway
        ("pel-test-runner", "analyst-a"): (["financial_analyst"], "financial_reporting"),
        ("pel-test-runner", "employee-a"): (["employee"], None),
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    candidates = [c.name for c in live_real.gateway.service.all_capabilities()]
    for (client, user), (roles, purpose) in people.items():
        token = tokens.password(client, user)
        shown = {t["name"] for t in live_real.post(body, token).json()["result"]["tools"]}
        for capability in candidates:
            question: dict[str, Any] = {"check": "allow_execution", "capability": capability,
                                        "roles": roles}  # fmt: skip
            if purpose:
                question["purpose"] = purpose
            verdict = operator.post("/api/v1/policy/simulate", question).json()["allowed"]
            assert verdict == (capability in shown), (user, capability)


def test_prompts_and_model_output_stay_out_of_logs(
    live_ask: LiveReal, planner: Any, tokens: Tokens, migrator: Any,
    caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    from tests.services.test_p45_ask import aggregate, ask

    caplog.set_level(logging.DEBUG)
    new_grant(migrator, "user-analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    planner.explain = lambda values: {
        "answer": f"MODEL-CANARY-4417 The value is {values[0]:,}.", "numbers": values[:1]}  # fmt: skip
    result = ask(live_ask, tokens.password("pel-test-runner", "analyst-a"),
                 "PROMPT-CANARY-9902 What is the average salary in engineering?")  # fmt: skip
    assert result["releases"]  # the request really ran through the planner and the gateway
    logged = caplog.text
    assert "PROMPT-CANARY-9902" not in logged
    assert "MODEL-CANARY-4417" not in logged
    assert str(result["releases"][0]["result"]["value"]) not in logged
