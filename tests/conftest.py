"""Shared fixtures. Everything here is synthetic."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from pel_core.audit import AuditLog
from pel_core.gateway.app import DevGateway, build_dev_gateway
from pel_core.gateway.service import GatewayService
from pel_core.guard import ReleaseGuard
from pel_core.ledger import MemoryReleaseCommitter
from pel_core.policy import CedarPolicyEngine, PolicySet, load_policy_set
from pel_core.receipts import ReceiptSigner
from pel_core.registry import CapabilityRegistry
from pel_core.registry.builtin import BUILTIN_CAPABILITIES
from pel_core.runtime.aggregate import SyntheticFinanceStore
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.settings import PelMode, Settings
from pel_core.synthetic import CANARY_MARK, SyntheticDataset, generate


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


# --- P1 gateway fixtures -----------------------------------------------------


class FakeClock:
    """A clock the test moves by hand."""

    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def clock(now: datetime) -> FakeClock:
    return FakeClock(now)


REPO = Path(__file__).resolve().parents[1]
POLICY_DIR = REPO / "policies"


@pytest.fixture(scope="session")
def policies() -> PolicySet:
    return load_policy_set(POLICY_DIR)


@pytest.fixture
def test_settings(clean_env: pytest.MonkeyPatch) -> Settings:
    return Settings(
        mode=PelMode.TEST,
        enable_test_identity=True,
        enable_mock_adapters=True,
        policy_dir=POLICY_DIR,
    )


def make_service(
    clock: Any,
    store: Any,
    audit: Any = None,
    *,
    policies: PolicySet | None = None,
    committer: Any = None,
) -> GatewayService:
    """A gateway service wired like the test-mode gateway, with replaceable parts."""
    policies = policies or load_policy_set(POLICY_DIR)
    audit = audit if audit is not None else AuditLog()
    if committer is None:
        committer = MemoryReleaseCommitter(ReceiptSigner.ephemeral(), audit, clock)
    return GatewayService(
        registry=CapabilityRegistry(BUILTIN_CAPABILITIES),
        policy=CedarPolicyEngine(policies, clock=clock),
        store=store,
        release_guard=ReleaseGuard(clock),
        committer=committer,
        audit=audit,
        clock=clock,
        policy_hash=policies.hash,
    )


@pytest.fixture(scope="session")
def dataset() -> SyntheticDataset:
    return generate()


@pytest.fixture
def gateway(test_settings: Settings, clock: FakeClock) -> Iterator[DevGateway]:
    built = build_dev_gateway(test_settings, clock)
    yield built
    built.close()


@pytest.fixture
def open_store(
    test_settings: Settings, dataset: SyntheticDataset
) -> Iterator[Callable[..., SyntheticFinanceStore]]:
    """Build a store (or a subclass of it) that is closed when the test ends."""
    opened: list[SyntheticFinanceStore] = []

    def build(
        cls: type[SyntheticFinanceStore] = SyntheticFinanceStore, *extra: Any
    ) -> SyntheticFinanceStore:
        store = cls(test_settings, dataset, *extra)
        opened.append(store)
        return store

    yield build
    for store in opened:
        store.close()


@pytest.fixture
def context_for(gateway: DevGateway) -> Callable[[str], TrustedContext]:
    """Resolve a synthetic principal the way a request would: through a fresh token."""

    def resolve(principal_key: str) -> TrustedContext:
        context = gateway.identity.resolve_token(gateway.identity.issue_token(principal_key))
        assert context is not None
        return context

    return resolve


def find_leaks(text: str, dataset: SyntheticDataset) -> list[str]:
    """Everything in ``text`` that identifies an individual synthetic record."""
    leaks: list[str] = []
    if CANARY_MARK.lower() in text.lower():
        leaks.append("canary marker")
    numbers = {int(token) for token in re.findall(r"(?<![\w.])\d+(?![\w.])", text)}
    leaks.extend(
        f"individual salary {value}" for value in sorted(numbers & dataset.individual_salaries())
    )
    return leaks


@pytest.fixture
def leaks_in(dataset: SyntheticDataset) -> Callable[[str], list[str]]:
    return lambda text: find_leaks(text, dataset)
