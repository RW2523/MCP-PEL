"""Final stabilization: security fixes found by the end-to-end read (2026-12-22).

- An effect class outside the reviewed set (``ADMIN``, or an ``EXTERNAL_EFFECT`` not in
  ``EXTERNAL_EFFECTS``) is refused even when every policy check would allow it: the gate does not
  depend on the policy files or on any annotation.
- Tool annotations are hints for hosts only: flipping ``open_world`` or ``destructive`` changes no
  authorization decision.
- The test job tool is not registered unless ``PEL_ENABLE_MOCK_JOBS`` is set; real mode never
  sets it by default.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from pel_core.errors import PelError
from pel_core.gateway.service import EXTERNAL_EFFECTS, GatewayService
from pel_core.registry import CapabilityRegistry
from pel_core.registry.jobs import TEST_ONLY_CAPABILITIES
from pel_core.schemas import (
    CapabilityDefinition,
    DecisionEffect,
    PolicyCheck,
    PolicyDecision,
    ReasonCode,
    RecipientProfile,
    ReleaseFormat,
    SideEffectClass,
    TrustedContext,
)
from pel_core.settings import PelMode, Settings

NOW = datetime(2026, 12, 22, 21, 0, tzinfo=UTC)
CLOSED: dict[str, Any] = {"type": "object", "additionalProperties": False, "properties": {}}


class AllowEverything:
    """A policy stand-in that allows every check, so only the gateway's own gates decide."""

    def _ok(self, check: PolicyCheck) -> PolicyDecision:
        return PolicyDecision(
            decision_id=f"dec-{secrets.token_hex(8)}", check=check, effect=DecisionEffect.ALLOW,
            reason=ReasonCode.PERMITTED_BY_POLICY, policy_version="pv-test", decided_at=NOW,
            policy_id="allow-everything", expires_at=NOW + timedelta(minutes=5),
        )  # fmt: skip

    def allow_execution(self, ctx: TrustedContext, capability: str) -> PolicyDecision:
        return self._ok(PolicyCheck.EXECUTION)

    def authorize_effect(self, ctx: TrustedContext, capability: str) -> PolicyDecision:
        return self._ok(PolicyCheck.EFFECT)


def ctx() -> TrustedContext:
    return TrustedContext(
        user_id="user-analyst-a", tenant_id="tenant-synth-a",
        roles=frozenset({"financial_analyst"}), client_id="pel-test-runner",
        device_id="device-test-runner", device_enrolled=True, session_id="sess-test",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE, issued_at=NOW - timedelta(minutes=1),
        expires_at=NOW + timedelta(hours=1), policy_version="pv-test",
    )  # fmt: skip


def definition(name: str, effect: SideEffectClass, **hints: bool) -> CapabilityDefinition:
    return CapabilityDefinition(
        name=name, version="0.1.0", description="test", input_schema=CLOSED,
        output_schema={"type": "object", "additionalProperties": False,
                       "properties": {"ok": {"type": "boolean"}}},
        side_effect=effect, release_formats=frozenset({ReleaseFormat.SUMMARY}), **hints,
    )  # fmt: skip


def service(*definitions: CapabilityDefinition) -> tuple[GatewayService, list[str]]:
    ran: list[str] = []

    def handler_for(name: str) -> Any:
        def handler(c: TrustedContext, a: Any) -> dict[str, bool]:
            ran.append(name)
            return {"ok": True}

        return handler

    built = GatewayService(
        registry=CapabilityRegistry(definitions), policy=AllowEverything(),  # type: ignore[arg-type]
        store=None, release_guard=None, committer=None, audit=None,  # type: ignore[arg-type]
        clock=lambda: NOW, policy_hash="pv-test",
        extra_tools={d.name: handler_for(d.name) for d in definitions},
    )  # fmt: skip
    return built, ran


def call(svc: GatewayService, name: str) -> Any:
    return svc._dispatch(ctx(), name, {}, _trace())


def _trace() -> Any:
    from pel_core.gateway.service import _Trace

    return _Trace()


def test_admin_and_unlisted_external_effects_are_refused_whatever_the_policy_says() -> None:
    svc, ran = service(
        definition("rotate_signing_keys", SideEffectClass.ADMIN),
        definition("post_to_slack", SideEffectClass.EXTERNAL_EFFECT, open_world=True),
        definition("send_agent_notification", SideEffectClass.EXTERNAL_EFFECT, open_world=True),
    )
    for refused in ("rotate_signing_keys", "post_to_slack"):
        with pytest.raises(PelError) as error:
            call(svc, refused)
        assert error.value.reason is ReasonCode.EXPLICIT_DENY, refused
    assert call(svc, "send_agent_notification") == {"ok": True}
    assert ran == ["send_agent_notification"]
    assert frozenset({"send_agent_notification"}) == EXTERNAL_EFFECTS


EFFECTS = [SideEffectClass.NONE, SideEffectClass.PRIVATE_WRITE, SideEffectClass.EXTERNAL_EFFECT,
           SideEffectClass.ADMIN]  # fmt: skip
HINTS: list[dict[str, bool]] = [{}, {"open_world": True}, {"destructive": True},
                                {"open_world": True, "destructive": True}]  # fmt: skip


@pytest.mark.parametrize("effect", EFFECTS)
def test_annotations_change_no_decision(effect: SideEffectClass) -> None:
    name = "send_agent_notification" if effect is SideEffectClass.EXTERNAL_EFFECT else "a_tool"
    outcomes = []
    for hints in HINTS:
        if hints.get("destructive") and effect is SideEffectClass.NONE:
            continue  # a read cannot be declared destructive
        svc, _ = service(definition(name, effect, **hints))
        try:
            outcomes.append(("allowed", call(svc, name)))
        except PelError as error:
            outcomes.append(("refused", error.reason))
    assert len(set(map(str, outcomes))) == 1, outcomes


def test_the_test_job_tool_is_off_unless_switched_on() -> None:
    assert frozenset({"submit_mock_task"}) == TEST_ONLY_CAPABILITIES
    assert Settings(mode=PelMode.REAL).enable_mock_jobs is False


def test_a_nearly_full_disk_refuses_new_work_and_an_unreadable_one_counts_as_full(
    tmp_path: Any,
) -> None:
    from pel_core.budgets import BUDGETS, DiskGuard

    def usage(free_mib: int) -> Any:
        return lambda path: (10**12, 0, free_mib * 2**20)

    assert DiskGuard(tmp_path, 100, usage(101)).ok()
    assert not DiskGuard(tmp_path, 100, usage(99)).ok()

    def broken(path: Any) -> Any:
        raise OSError("gone")

    assert not DiskGuard(tmp_path, 100, broken).ok()
    kinds = {(b.resource, b.kind) for b in BUDGETS}
    # Every resource the owner listed has a named enforcement, and GPU is never called hard:
    # the GB10 has no partitioning, so it is admission and scheduling only.
    for resource in ("cpu", "memory", "gpu", "disk", "time", "concurrency", "network"):
        assert any(r == resource for r, _ in kinds), resource
    assert ("gpu", "hard") not in kinds
