"""Test-only components must refuse real mode on their own, not rely on Settings alone.

``Settings`` already rejects test shortcuts in real mode. These tests build a
settings object that skips that validation, the way a future bug or a careless
refactor might, and confirm every mock component still refuses to load.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from pel_core.gateway.app import build_dev_gateway
from pel_core.gateway.mcp_server import build_mcp_server
from pel_core.identity.dev import DevIdentityProvider
from pel_core.runtime.aggregate import SyntheticFinanceStore
from pel_core.settings import MockOnlyFeatureError, PelMode, Settings
from pel_core.synthetic import SyntheticDataset

SRC = Path(__file__).resolve().parents[2] / "src" / "pel_core"


@pytest.fixture
def forged_real_settings() -> Settings:
    """Real mode with every test shortcut switched on, bypassing validation."""
    return Settings.model_construct(
        mode=PelMode.REAL,
        enable_test_identity=True,
        enable_mock_adapters=True,
        strict_local=True,
        port=8765,
        dev_token_file=Path("var/dev-tokens.json"),
    )


def test_identity_provider_refuses_real_mode(forged_real_settings: Settings, clock: Any) -> None:
    with pytest.raises(MockOnlyFeatureError, match="real mode"):
        DevIdentityProvider(forged_real_settings, clock)


def test_synthetic_store_refuses_real_mode(
    forged_real_settings: Settings, dataset: SyntheticDataset
) -> None:
    with pytest.raises(MockOnlyFeatureError, match="real mode"):
        SyntheticFinanceStore(forged_real_settings, dataset)


def test_gateway_composition_refuses_real_mode(forged_real_settings: Settings, clock: Any) -> None:
    with pytest.raises(MockOnlyFeatureError, match="real mode"):
        build_dev_gateway(forged_real_settings, clock)


@pytest.mark.parametrize(("identity", "mocks"), [(False, False), (True, False), (False, True)])
def test_gateway_needs_both_test_switches(
    clean_env: pytest.MonkeyPatch, clock: Any, identity: bool, mocks: bool
) -> None:
    settings = Settings(
        mode=PelMode.TEST, enable_test_identity=identity, enable_mock_adapters=mocks
    )
    with pytest.raises(MockOnlyFeatureError):
        build_dev_gateway(settings, clock)


def test_no_request_telemetry_middleware_is_installed(gateway: Any) -> None:
    server = build_mcp_server(gateway.service, gateway.identity)
    assert server.middleware == []


def test_the_bind_address_is_a_constant_not_a_setting() -> None:
    assert "host" not in Settings.model_fields
    app_source = (SRC / "gateway" / "app.py").read_text()
    main_source = (SRC / "gateway" / "__main__.py").read_text()
    assert 'LOOPBACK_HOST = "127.0.0.1"' in app_source
    assert "host=LOOPBACK_HOST" in app_source
    assert "host=LOOPBACK_HOST" in main_source
    for source in (app_source, main_source):
        assert "0.0.0.0" not in source  # noqa: S104


def test_core_never_imports_a_network_client_or_runs_a_process() -> None:
    """The gateway serves requests; nothing in it may call out or shell out (preflight aside)."""
    banned = ("import httpx", "import requests", "import urllib", "import socket", "os.system")
    process_users = []
    for path in sorted(SRC.rglob("*.py")):
        source = path.read_text()
        for needle in banned:
            assert needle not in source, f"{needle!r} in {path.relative_to(SRC)}"
        if "import subprocess" in source:
            process_users.append(path.relative_to(SRC).as_posix())
    assert process_users == ["preflight.py"]


def test_there_is_exactly_one_sql_statement_that_reads_data() -> None:
    selects = []
    for path in sorted(SRC.rglob("*.py")):
        selects += [
            (path.relative_to(SRC).as_posix(), line.strip())
            for line in path.read_text().splitlines()
            if "SELECT" in line.upper() and '"' in line and not line.strip().startswith("#")
        ]
    assert [name for name, _ in selects] == ["runtime/aggregate.py"]
    assert "COUNT(salary_usd), COALESCE(SUM(salary_usd), 0)" in selects[0][1]
