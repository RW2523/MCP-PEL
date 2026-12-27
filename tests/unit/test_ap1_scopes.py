"""AP1 (ADR-0045): an application reaches only the tool groups the owner allowed it, at discovery
and at every call, and the ceiling only narrows what the person may do; it never adds."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from tests.conftest import POLICY_DIR

from pel_core.applications import APP_CLIENT, checked_scopes
from pel_core.audit import AuditLog
from pel_core.catalog import SCOPE_GROUPS, all_groups, tool_scopes
from pel_core.errors import PelError
from pel_core.gateway.service import GatewayService
from pel_core.guard import ReleaseGuard
from pel_core.ledger import MemoryReleaseCommitter
from pel_core.policy import CedarPolicyEngine, load_policy_set
from pel_core.receipts import ReceiptSigner
from pel_core.registry import CapabilityRegistry
from pel_core.registry.artifacts import ARTIFACT_CAPABILITIES
from pel_core.registry.builtin import BUILTIN_CAPABILITIES
from pel_core.schemas import ErrorCode, ReasonCode, SideEffectClass, TrustedContext
from pel_core.scopes import SCOPE_PATTERN, required_scope, within_client_scopes

AVERAGE = {
    "operation": "calculate_average",
    "resource": "finance_db",
    "parameters": {"field": "salary_usd", "department": "engineering"},
}


def test_every_catalog_group_has_one_stable_scope_name() -> None:
    groups, _, _ = all_groups()
    titles = [title for title, _, _ in groups]
    assert set(titles) == set(SCOPE_GROUPS), "a new or renamed group needs a scope name"
    names = list(SCOPE_GROUPS.values())
    assert len(names) == len(set(names))
    for name in names:
        assert SCOPE_PATTERN.fullmatch(f"{name}:read")
        assert SCOPE_PATTERN.fullmatch(f"{name}:write")
    seen: dict[str, str] = {}
    for title, _, defined in groups:
        for definition in defined:
            assert seen.setdefault(definition.name, title) == title, definition.name
    assert set(tool_scopes()) == set(seen)


def test_read_tools_need_read_and_every_other_tool_needs_write() -> None:
    for definition in ARTIFACT_CAPABILITIES:
        need = required_scope(definition, "private_files")
        expected = "read" if definition.side_effect is SideEffectClass.NONE else "write"
        assert need == f"private_files:{expected}"
    listed = next(d for d in ARTIFACT_CAPABILITIES if d.name == "list_artifacts")
    stored = next(d for d in ARTIFACT_CAPABILITIES if d.name == "store_artifact")
    groups = {"list_artifacts": "private_files", "store_artifact": "private_files"}
    ctx = _app_ctx_stub(frozenset({"private_files:read"}))
    assert within_client_scopes(ctx, listed, groups)
    assert not within_client_scopes(ctx, stored, groups)
    assert not within_client_scopes(ctx, listed, {})  # a tool in no group is outside every scope
    assert within_client_scopes(_app_ctx_stub(None), stored, {})  # not an application


def _app_ctx_stub(scopes: frozenset[str] | None) -> Any:
    class Stub:
        client_scopes = scopes

    return Stub()


def test_scopes_and_app_ids_are_checked_before_anything_is_stored() -> None:
    assert checked_scopes(["jobs:read", "jobs:read", "private_files:write"]) == (
        "jobs:read", "private_files:write")  # fmt: skip
    for bad in ("jobs:admin", "nosuchgroup:read", "jobs", "Jobs:read", "jobs:read "):
        with pytest.raises(ValueError, match="unknown scope"):
            checked_scopes([bad])
    assert APP_CLIENT.fullmatch("pel-app-notes")
    for bad in ("pel-test-runner", "pel-app-", "pel-app-Notes", "pel-app-" + "a" * 41):
        assert not APP_CLIENT.fullmatch(bad)


@pytest.fixture
def service(clock: Any, open_store: Callable[..., Any]) -> GatewayService:
    policies = load_policy_set(POLICY_DIR)
    audit = AuditLog()
    return GatewayService(
        registry=CapabilityRegistry(BUILTIN_CAPABILITIES),
        policy=CedarPolicyEngine(policies, clock=clock), store=open_store(),
        release_guard=ReleaseGuard(clock),
        committer=MemoryReleaseCommitter(ReceiptSigner.ephemeral(), audit, clock),
        audit=audit, clock=clock, policy_hash=policies.hash, tool_scopes=tool_scopes(),
    )  # fmt: skip


def as_app(ctx: TrustedContext, *scopes: str) -> TrustedContext:
    return ctx.model_copy(update={"client_scopes": frozenset(scopes)})


def test_an_application_sees_and_runs_only_its_scopes(
    service: GatewayService, context_for: Callable[[str], TrustedContext]
) -> None:
    analyst = context_for("analyst")
    everything = {d.name for d in service.visible_capabilities(analyst)}
    assert "compute_privately" in everything
    assert service.visible_capabilities(as_app(analyst)) == ()  # no scopes: nothing at all
    with pytest.raises(PelError) as refused:
        service.call(as_app(analyst, "jobs:read"), "compute_privately", AVERAGE)
    assert (refused.value.code, refused.value.reason) == (
        ErrorCode.POLICY_DENIED, ReasonCode.OUTSIDE_CLIENT_SCOPE)  # fmt: skip
    assert service.permits(as_app(analyst, "jobs:read"), "compute_privately") is False
    allowed = as_app(analyst, "private_data:read")
    assert {d.name for d in service.visible_capabilities(allowed)} == everything
    released: Any = service.call(allowed, "compute_privately", AVERAGE)
    assert released["release"]["format"] == "aggregate"


def test_the_ceiling_never_adds_what_the_person_may_not_do(
    service: GatewayService, context_for: Callable[[str], TrustedContext]
) -> None:
    employee = context_for("employee")
    assert "compute_privately" not in {d.name for d in service.visible_capabilities(employee)}
    wide = as_app(employee, *(f"{g}:{m}" for g in SCOPE_GROUPS.values() for m in ("read", "write")))
    assert "compute_privately" not in {d.name for d in service.visible_capabilities(wide)}
    with pytest.raises(PelError) as refused:
        service.call(wide, "compute_privately", AVERAGE)
    assert refused.value.code is ErrorCode.POLICY_DENIED
    assert refused.value.reason is not ReasonCode.OUTSIDE_CLIENT_SCOPE  # Cedar said no
