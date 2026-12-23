"""Settings must fail closed: no test shortcut can be active in real mode."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from pel_core.settings import MockOnlyFeatureError, PelMode, Settings, require_test_mode


def test_unset_environment_means_real_mode_with_no_shortcuts(
    clean_env: pytest.MonkeyPatch,
) -> None:
    settings = Settings()
    assert settings.mode is PelMode.REAL
    assert settings.enable_test_identity is False
    assert settings.enable_mock_adapters is False
    assert settings.strict_local is True


def test_test_mode_may_enable_shortcuts(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("PEL_MODE", "test")
    clean_env.setenv("PEL_ENABLE_TEST_IDENTITY", "true")
    clean_env.setenv("PEL_ENABLE_MOCK_ADAPTERS", "true")
    settings = Settings()
    assert settings.mode is PelMode.TEST
    assert settings.enable_test_identity is True
    assert settings.enable_mock_adapters is True


@pytest.mark.parametrize("flag", ["PEL_ENABLE_TEST_IDENTITY", "PEL_ENABLE_MOCK_ADAPTERS"])
def test_real_mode_refuses_to_start_with_a_test_shortcut(
    clean_env: pytest.MonkeyPatch, flag: str
) -> None:
    clean_env.setenv("PEL_MODE", "real")
    clean_env.setenv(flag, "true")
    with pytest.raises(ValidationError, match=flag):
        Settings()


@pytest.mark.parametrize("flag", ["PEL_ENABLE_TEST_IDENTITY", "PEL_ENABLE_MOCK_ADAPTERS"])
def test_shortcut_without_a_mode_is_refused(clean_env: pytest.MonkeyPatch, flag: str) -> None:
    clean_env.setenv(flag, "true")
    with pytest.raises(ValidationError, match="real mode"):
        Settings()


@pytest.mark.parametrize("name", ["PEL_MOED", "PEL_HOST", "PEL_BIND", "pel_enable_everything"])
def test_unknown_or_mistyped_variable_refuses_to_start(
    clean_env: pytest.MonkeyPatch, name: str
) -> None:
    clean_env.setenv(name, "test")
    with pytest.raises(ValidationError, match="unknown settings"):
        Settings()
    with pytest.raises(ValidationError, match="unknown settings"):
        Settings(mode=PelMode.TEST)


def test_gateway_settings_have_safe_defaults(clean_env: pytest.MonkeyPatch) -> None:
    settings = Settings()
    assert settings.port == 8765
    assert not settings.dev_token_file.is_absolute()
    assert settings.dev_token_file.parts[0] == "var"
    assert "host" not in Settings.model_fields


@pytest.mark.parametrize("port", ["0", "80", "1023", "65536", "-1", "http"])
def test_privileged_or_invalid_ports_are_rejected(clean_env: pytest.MonkeyPatch, port: str) -> None:
    clean_env.setenv("PEL_PORT", port)
    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("value", ["prod", "TEST ", "", "1"])
def test_unknown_mode_value_is_rejected(clean_env: pytest.MonkeyPatch, value: str) -> None:
    clean_env.setenv("PEL_MODE", value)
    with pytest.raises(ValidationError):
        Settings()


def test_settings_cannot_be_changed_after_load(clean_env: pytest.MonkeyPatch) -> None:
    settings = Settings()
    with pytest.raises(ValidationError):
        settings.mode = PelMode.TEST  # type: ignore[misc]


def test_mock_only_guard_blocks_real_mode(clean_env: pytest.MonkeyPatch) -> None:
    with pytest.raises(MockOnlyFeatureError, match="mock adapter"):
        require_test_mode(Settings(), "mock adapter")


def test_mock_only_guard_passes_in_test_mode(clean_env: pytest.MonkeyPatch) -> None:
    clean_env.setenv("PEL_MODE", "test")
    require_test_mode(Settings(), "mock adapter")


# --- P2.8: public addresses ------------------------------------------------------------


def test_default_public_address_is_loopback_on_the_gateway_port(
    clean_env: pytest.MonkeyPatch,
) -> None:
    settings = Settings(port=9123)
    assert settings.resource_url == "http://127.0.0.1:9123/mcp"
    assert settings.public_host == "127.0.0.1:9123"


def test_a_tailscale_name_is_accepted_with_https(clean_env: pytest.MonkeyPatch) -> None:
    settings = Settings.model_validate(
        {
            "public_url": "https://spark.tail0000.ts.net",
            "issuer_url": "https://spark.tail0000.ts.net:8443/realms/mcp-pel",
            "issuer_keys_url": "http://127.0.0.1:18080/realms/mcp-pel",
        }
    )
    assert settings.resource_url == "https://spark.tail0000.ts.net/mcp"
    assert settings.public_host == "spark.tail0000.ts.net"


@pytest.mark.parametrize(
    "fields",
    [
        {"public_url": "http://spark.tail0000.ts.net"},  # no TLS off loopback
        {"public_url": "https://mcp.example.com"},  # not a Tailscale name
        {"public_url": "https://spark.tail0000.ts.net.evil.com"},
        {"public_url": "https://10.0.0.5"},
        {"public_url": "http://127.0.0.1:9999"},  # loopback, wrong port
        {"public_url": "https://127.0.0.1:8765"},
        {"public_url": "https://spark.tail0000.ts.net/prefix"},
        {"issuer_url": "https://login.example.com/realms/x"},
        {"issuer_keys_url": "http://keys.example.com/realms/x"},
        {"issuer_keys_url": "https://127.0.0.1:18080/realms/x"},
    ],
)
def test_public_addresses_must_be_loopback_or_tailnet(
    clean_env: pytest.MonkeyPatch, fields: dict[str, str]
) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(fields)


def test_operator_file_must_be_owner_only_and_known_keys_only(
    clean_env: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pel_core.secrets import SecretFileError

    path = tmp_path / "pel.env"
    path.write_text(
        "PEL_PUBLIC_URL=https://spark.tail0000.ts.net\n"
        "PEL_ISSUER_URL=https://spark.tail0000.ts.net:8443/realms/mcp-pel\n"
    )
    path.chmod(0o600)
    assert Settings.from_operator_file(path).public_host == "spark.tail0000.ts.net"
    assert Settings.from_operator_file(tmp_path / "missing.env").public_url is None
    path.chmod(0o640)
    with pytest.raises(SecretFileError):
        Settings.from_operator_file(path)
    path.chmod(0o600)
    path.write_text("PEL_NOT_A_SETTING=1\n")
    with pytest.raises(ValidationError):
        Settings.from_operator_file(path)


def test_real_mode_refuses_to_run_model_steps_unconfined(clean_env: pytest.MonkeyPatch) -> None:
    """Remediation R4: switching per-step isolation off is a diagnosis shortcut, never a real
    setting (it would run model, document and image steps with no kernel caps)."""
    clean_env.setenv("PEL_MODE", "real")
    clean_env.setenv("PEL_ISOLATE_ADAPTER_STEPS", "false")
    with pytest.raises(ValidationError, match="PEL_ISOLATE_ADAPTER_STEPS"):
        Settings()
