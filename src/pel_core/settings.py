"""Validated process settings.

The one rule this module exists to enforce: test-only shortcuts can never be
active in real mode. The default mode is ``real``, so a missing or mistyped
variable removes shortcuts instead of enabling them.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class PelMode(StrEnum):
    """How the process is allowed to behave."""

    TEST = "test"
    """Synthetic data, mock adapters and the test identity may be used."""

    REAL = "real"
    """Only real identity, policy and adapters. Mock-only code refuses to load."""


class MockOnlyFeatureError(RuntimeError):
    """A test-only feature was requested while running in real mode."""


class Settings(BaseSettings):
    """Process settings, read from ``PEL_*`` environment variables.

    Secrets are not settings. Keys and tokens arrive through secret mounts in
    later phases and never through this class.
    """

    model_config = SettingsConfigDict(
        env_prefix="PEL_",
        extra="forbid",
        frozen=True,
        case_sensitive=False,
    )

    mode: PelMode = PelMode.REAL
    """Fail closed: unset means real mode."""

    enable_test_identity: bool = False
    """Map a development credential to a server-held test identity. Test mode only."""

    enable_mock_adapters: bool = False
    """Register in-memory mock adapters. Test mode only."""

    strict_local: bool = True
    """No external model or network fallback. Turning this off is a policy decision."""

    @model_validator(mode="after")
    def _no_test_shortcuts_in_real_mode(self) -> Self:
        if self.mode is PelMode.REAL:
            enabled = [
                name
                for name, value in (
                    ("PEL_ENABLE_TEST_IDENTITY", self.enable_test_identity),
                    ("PEL_ENABLE_MOCK_ADAPTERS", self.enable_mock_adapters),
                )
                if value
            ]
            if enabled:
                raise ValueError(
                    "refusing to start: test-only settings are enabled in real mode: "
                    + ", ".join(enabled)
                )
        return self


def require_test_mode(settings: Settings, feature: str) -> None:
    """Guard for the first line of any mock-only code path.

    Raises:
        MockOnlyFeatureError: if the process is not in test mode.
    """
    if settings.mode is not PelMode.TEST:
        raise MockOnlyFeatureError(f"{feature} is test-only and cannot load in real mode")
