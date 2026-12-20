"""Settings must fail closed: no test shortcut can be active in real mode."""

from __future__ import annotations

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
