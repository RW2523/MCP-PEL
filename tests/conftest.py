"""Shared fixtures. Everything here is synthetic."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from pel_core.schemas import RecipientProfile


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def context_fields(now: datetime) -> dict[str, Any]:
    """Field values for a valid analyst TrustedContext with a 60-minute grant."""
    return {
        "user_id": "user-analyst-1",
        "tenant_id": "tenant-synth-a",
        "roles": frozenset({"financial_analyst"}),
        "client_id": "client-test-host",
        "device_id": "device-test-mac",
        "device_enrolled": True,
        "session_id": "session-0001",
        "recipient_profile": RecipientProfile.EXTERNAL_SAFE,
        "issued_at": now,
        "expires_at": now + timedelta(minutes=60),
        "policy_version": "policy-v1",
        "grant_id": "grant-0001",
        "purpose": "financial_reporting",
    }


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """An environment with no PEL_* variables set."""
    for name in [key for key in os.environ if key.upper().startswith("PEL_")]:
        monkeypatch.delenv(name)
    return monkeypatch
