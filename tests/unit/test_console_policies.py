"""P8 policies: admin authority (the operator console) and data authority stay apart, and raw
artifact content reaches only a person's managed viewer."""

from __future__ import annotations

from typing import Any

import pytest

from pel_core.policy import CedarPolicyEngine
from pel_core.policy.documents import PolicyDocument, PolicySet
from pel_core.schemas import RecipientProfile, ReleaseFormat, TrustedContext

CONSOLE = ("console_status", "console_jobs", "console_audit", "console_approvals",
           "console_decide", "console_simulate")  # fmt: skip
DATA = ("compute_privately", "compare_privately", "store_artifact", "list_artifacts",
        "run_agent", "run_workflow", "ask", "search_documents")  # fmt: skip


def who(context_fields: dict[str, Any], **changes: Any) -> TrustedContext:
    return TrustedContext(**{**context_fields, **changes})


@pytest.fixture
def operator(context_fields: dict[str, Any]) -> TrustedContext:
    return who(context_fields, user_id="user-operator-a", roles=frozenset({"pel_operator"}),
               purpose=None, grant_id=None)  # fmt: skip


@pytest.fixture
def engine(clock: Any, policies: PolicySet) -> CedarPolicyEngine:
    return CedarPolicyEngine(policies, clock=clock)


def test_an_operator_gets_console_actions_and_no_data(
    engine: CedarPolicyEngine, operator: TrustedContext
) -> None:
    for action in CONSOLE:
        assert engine.allow_execution(operator, action).allowed, action
    for capability in DATA:
        assert not engine.allow_execution(operator, capability).allowed, capability
    assert not engine.authorize_read(operator, "compute_privately", "finance_db", "average").allowed
    assert not engine.allow_release(
        operator, "compute_privately", "finance_db", ReleaseFormat.AGGREGATE
    ).allowed
    viewing = operator.model_copy(update={"recipient_profile": RecipientProfile.MANAGED_VIEWER})
    assert not engine.allow_artifact_access(viewing, "art-1").allowed


def test_data_roles_get_no_console_action(
    engine: CedarPolicyEngine, context_fields: dict[str, Any]
) -> None:
    for roles in ({"financial_analyst"}, {"employee"}, {"hr_admin"}):
        person = who(context_fields, roles=frozenset(roles))
        for action in CONSOLE:
            assert not engine.allow_execution(person, action).allowed, (roles, action)


def test_an_unenrolled_operator_device_gets_nothing(
    engine: CedarPolicyEngine, operator: TrustedContext
) -> None:
    unenrolled = operator.model_copy(update={"device_enrolled": False})
    for action in CONSOLE:
        assert not engine.allow_execution(unenrolled, action).allowed


def test_raw_artifacts_reach_only_the_managed_viewer(
    engine: CedarPolicyEngine, context_fields: dict[str, Any]
) -> None:
    person = who(context_fields)
    viewer = person.model_copy(update={"recipient_profile": RecipientProfile.MANAGED_VIEWER})
    assert engine.allow_artifact_access(viewer, "art-1").allowed
    assert engine.allow_execution(viewer, "viewer_list_artifacts").allowed
    for profile in (RecipientProfile.EXTERNAL_SAFE, RecipientProfile.LOCAL_PRIVATE):
        other = person.model_copy(update={"recipient_profile": profile})
        assert not engine.allow_artifact_access(other, "art-1").allowed, profile
    # The viewer is not a back door into MCP capabilities.
    assert not engine.allow_execution(viewer, "compute_privately").allowed
    unenrolled = viewer.model_copy(update={"device_enrolled": False})
    assert not engine.allow_artifact_access(unenrolled, "art-1").allowed
    agent = viewer.model_copy(update={"agent_id": "agent-ext-1", "delegation_parent": "user-x"})
    assert not engine.allow_artifact_access(agent, "art-1").allowed


BASE: dict[str, Any] = {"id": "test_policy", "version": 1, "effect": "permit", "description": "x"}


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"checks": ["allow_execution"], "roles": ["pel_operator", "employee"],
          "capabilities": ["console_status"], "recipient_profiles": ["external_safe"]},
         "operator role alone"),
        ({"checks": ["allow_execution"], "roles": ["pel_operator"],
          "capabilities": ["console_status", "compute_privately"],
          "recipient_profiles": ["external_safe"]}, "operator role alone"),
        ({"checks": ["allow_execution"], "roles": ["pel_operator"],
          "capabilities": ["compute_privately"], "recipient_profiles": ["external_safe"]},
         "never data authority"),
        ({"checks": ["allow_execution"], "roles": ["employee"],
          "capabilities": ["console_decide"], "recipient_profiles": ["external_safe"]},
         "operator role alone"),
        ({"checks": ["allow_artifact_access"], "roles": ["employee"],
          "capabilities": ["view_artifact"], "recipient_profiles": ["external_safe"]},
         "managed viewer only"),
        ({"checks": ["allow_artifact_access", "allow_execution"], "roles": ["employee"],
          "capabilities": ["view_artifact"], "recipient_profiles": ["managed_viewer"]},
         "managed viewer only"),
        ({"checks": ["allow_artifact_access"], "roles": ["employee"],
          "capabilities": ["view_artifact", "store_artifact"],
          "recipient_profiles": ["managed_viewer"]}, "managed viewer only"),
        ({"checks": ["authorize_effect", "allow_execution"], "roles": ["employee"],
          "capabilities": ["delete_document"], "recipient_profiles": ["external_safe"]},
         "an effect permit carries no other check"),
    ],
)  # fmt: skip
def test_policies_that_mix_authorities_are_refused(fields: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        PolicyDocument.model_validate({**BASE, **fields}, strict=False)
