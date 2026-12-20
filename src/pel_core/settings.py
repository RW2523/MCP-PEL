"""Validated process settings.

The one rule this module exists to enforce: test-only shortcuts can never be
active in real mode. The default mode is ``real``, so a missing or mistyped
variable removes shortcuts instead of enabling them.
"""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AnyHttpUrl, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from pel_core.schemas import Identifier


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

    port: Annotated[int, Field(ge=1024, le=65535)] = 8765
    """Loopback port for the gateway. The bind address is not configurable in this phase."""

    dev_token_file: Path = Path("var/dev-tokens.json")
    """Where the test-mode gateway writes its throwaway tokens. Test mode only."""

    # --- P2: services on this machine. Every address is loopback in this phase. ---

    db_host: Literal["127.0.0.1"] = "127.0.0.1"
    """PostgreSQL address. Only loopback is accepted until ADR-0003's bind is approved."""

    db_port: Annotated[int, Field(ge=1024, le=65535)] = 54329
    db_name: Identifier = "mcp_pel"

    secrets_dir: Path = Path.home() / ".config" / "mcp-pel" / "secrets"
    """Owner-only directory holding service passwords. Never inside the repository."""

    receipt_key_file: Path = Path.home() / ".config" / "mcp-pel" / "keys" / "receipt-ed25519.pem"
    """Owner-only Ed25519 private key that signs release receipts (decided 2026-12-20)."""

    policy_dir: Path = Path("policies")
    """Directory of versioned policy files. Loaded and validated at start-up; any error refuses
    to start."""

    issuer_url: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:18080/realms/mcp-pel")
    """The one token issuer the gateway accepts (Keycloak realm)."""

    @model_validator(mode="after")
    def _no_unknown_settings(self) -> Self:
        """A ``PEL_*`` variable this class does not define is a mistake, not a no-op.

        Silently ignoring ``PEL_HOST`` or a misspelt flag would let an operator
        believe a setting took effect when it did not.
        """
        known = {f"PEL_{name}".upper() for name in type(self).model_fields}
        unknown = sorted(
            key for key in os.environ if key.upper().startswith("PEL_") and key.upper() not in known
        )
        if unknown:
            raise ValueError("refusing to start: unknown settings: " + ", ".join(unknown))
        return self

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

    @property
    def resource_url(self) -> str:
        """This gateway's canonical MCP resource URI: the audience every token must carry."""
        return f"http://127.0.0.1:{self.port}/mcp"


def require_test_mode(settings: Settings, feature: str) -> None:
    """Guard for the first line of any mock-only code path.

    Raises:
        MockOnlyFeatureError: if the process is not in test mode.
    """
    if settings.mode is not PelMode.TEST:
        raise MockOnlyFeatureError(f"{feature} is test-only and cannot load in real mode")
