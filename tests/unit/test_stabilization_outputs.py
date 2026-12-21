"""Output limits and the egress schema gate (stabilization R06, R20).

R06: ``ask`` results copied the planner's ``steps``, ``releases`` and ``capabilities`` lists
     without caps, and the gateway never checked any result against its declared output schema.
R20: ``get_job_result`` declared no shape for workflow or document results, so a correct result
     did not match the schema it was advertised under.
Now every result is capped where it is built, and the gateway withholds any result that does not
match its capability's output schema.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from tests.conftest import REPO

from pel_core.errors import PelError
from pel_core.gateway.app import DevGateway
from pel_core.gateway.job_tools import _public_ask, _public_result
from pel_core.jobs import Job, JobState
from pel_core.registry.artifacts import ARTIFACT_CAPABILITIES
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.registry.documents import (
    ANSWER_RESULT,
    DOCUMENT_CAPABILITIES,
    INDEX_RESULT,
    SEARCH_RESULT,
)
from pel_core.registry.jobs import (
    ASK_RESULT,
    GET_JOB_RESULT,
    INFERENCE_CAPABILITIES,
    JOB_CAPABILITIES,
    job_result_capability,
)
from pel_core.registry.workflows import workflow_result_schema
from pel_core.schemas import ErrorCode, ReasonCode, TrustedContext
from pel_core.workflows import load_templates

DOC = f"doc-{'a' * 32}"


def _job(capability: str, result: dict[str, Any]) -> Job:
    now = datetime.now(UTC)
    return Job(
        id=f"job-{secrets.token_hex(16)}", tenant_id="t", user_id="u", agent_id=None,
        client_id="c", grant_id=None, request_digest="0" * 64, capability=capability,
        side_effect="private_write", state=JobState.SUCCEEDED, attempts=1, max_attempts=1,
        lease_owner=None, lease_expires_at=None, not_before=now, deadline=now + timedelta(1),
        request={}, result=result, error_code=None,
    )  # fmt: skip


def test_ask_lists_and_strings_are_capped_to_the_schema() -> None:
    stored = {
        "intent": "invented_intent",
        "rejection": "r" * 500,
        "answer": "a" * 5000,
        "grounded": True,
        "steps": [{"capability": "c" * 300, "outcome": "made_up"} for _ in range(200)],
        "releases": [],
        "capabilities": [f"cap_{i}" for i in range(500)],
        "pcad": {"candidates": 0, "feasible": -3, "chosen": "anything"},
    }
    public = _public_ask(stored)
    assert len(public["steps"]) == 12  # type: ignore[arg-type]
    assert len(public["capabilities"]) == 64  # type: ignore[arg-type]
    assert public["intent"] is None
    assert Draft202012Validator(ASK_RESULT).is_valid(public)


def _workflow_schema() -> dict[str, Any]:
    capabilities = {
        c.name: c
        for c in (*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES, *JOB_CAPABILITIES,
                  *ARTIFACT_CAPABILITIES, *INFERENCE_CAPABILITIES, *DOCUMENT_CAPABILITIES)
    }  # fmt: skip
    templates = load_templates(REPO / "workflows", capabilities, skip_unavailable=True)
    assert "department_brief_v1" in templates
    return workflow_result_schema(templates)


def _samples() -> dict[str, dict[str, Any]]:
    return {
        "run_workflow": {
            "workflow": "department_brief_v1", "digest": "f" * 64,
            "outputs": {"average": 128907, "brief": "text"}, "label": "L2",
            "lineage": [{"node": "average", "capability": "compute_privately",
                         "outcome": "succeeded", "label": "L1", "receipt_id": "rcpt-1"}],
            "fallbacks_used": [],
        },
        "index_document": {"document_id": DOC, "chunks": 3, "label": "L2"},
        "search_documents": {"results": [
            {"document_id": DOC, "chunk": 0, "score": 0.9, "label": "L2", "excerpt": "x"}]},
        "answer_from_documents": {
            "answer": "x [1]", "grounded": True,
            "citations": [{"n": 1, "document_id": DOC, "chunk": 0, "excerpt": "x"}],
            "sources": [{"n": 1, "document_id": DOC, "chunk": 0, "excerpt": "x"}],
        },
    }  # fmt: skip


@pytest.mark.parametrize("capability", sorted(_samples()))
def test_get_job_result_declares_workflow_and_document_results(capability: str) -> None:
    job = _job(capability, _samples()[capability])
    body = {"job_id": job.id, "state": "succeeded", "result": _public_result(job)}
    full = job_result_capability(INDEX_RESULT, SEARCH_RESULT, ANSWER_RESULT, _workflow_schema())
    assert Draft202012Validator(full.output_schema).is_valid(body)
    # The fixed schema alone (what was advertised before the fix) does not describe it.
    assert not Draft202012Validator(GET_JOB_RESULT.output_schema).is_valid(body)


def test_a_result_off_its_schema_is_withheld(gateway: DevGateway, context_for: Any) -> None:
    ctx: TrustedContext = context_for("analyst")
    service: Any = gateway.service
    service._handlers["list_capabilities"] = lambda *_: {"capabilities": [], "leak": "x"}
    with pytest.raises(PelError) as caught:
        gateway.service.call(ctx, "list_capabilities", {})
    assert caught.value.code is ErrorCode.INTERNAL_ERROR


def test_an_agent_result_with_a_failed_computation_matches_its_schema() -> None:
    """R38, found by the egress check on the GB10: a compute step that exits non-zero is recorded
    as COMPUTE_EXIT_1, which the declared outcome pattern (letters only) refused, so a real agent
    result was withheld."""
    from pel_core.registry.jobs import AGENT_RESULT

    stored = {
        "profile": "analyst_v1", "digest": "a" * 64, "answer": "x", "stopped": "finished",
        "label": "L1", "turns": 4,
        "steps": [
            {"id": "c1", "tool": "compute_privately", "outcome": "succeeded", "label": "L1",
             "receipt_id": "rcpt-1"},
            {"id": "c2", "tool": "compute", "outcome": "COMPUTE_EXIT_1", "label": None},
            {"id": "c3", "tool": "compute", "outcome": "succeeded", "label": "L1"},
        ],
    }  # fmt: skip
    public = _public_result(_job("run_agent", stored))
    assert Draft202012Validator(AGENT_RESULT).is_valid(public)


def test_a_release_that_fails_its_output_check_is_never_recorded(
    gateway: DevGateway, context_for: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R39 (second audit): the output check ran after the ledger had recorded the release, so a
    result that never left still spent budget, got a receipt and was audited as released."""
    service: Any = gateway.service

    def refuse(definition: Any, payload: Any) -> None:
        raise PelError(ErrorCode.INTERNAL_ERROR, ReasonCode.INTERNAL_FAILURE)

    monkeypatch.setattr(service, "_check_output", refuse)
    before = len(gateway.committer.events)
    arguments = {"operation": "count", "resource": "finance_db",
                 "parameters": {"field": "salary_usd", "department": "engineering"}}  # fmt: skip
    with pytest.raises(PelError) as caught:
        gateway.service.call(context_for("analyst"), "compute_privately", arguments)
    assert caught.value.code is ErrorCode.INTERNAL_ERROR
    assert len(gateway.committer.events) == before  # nothing recorded as released
    assert gateway.audit.events[-1].outcome != "allowed"


def test_the_planners_dry_run_needs_write_authority_for_a_write(
    gateway: DevGateway, context_for: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R40 (second audit): ``would_allow`` skipped the effect check, so PCAD could rank a write
    as feasible for someone without write authority."""
    from pel_core.registry.artifacts import STORE_ARTIFACT
    from pel_core.schemas import PolicyDecision

    service: Any = gateway.service
    policy: Any = service._policy
    monkeypatch.setattr(service._registry, "get", lambda name: STORE_ARTIFACT)
    allowed = policy.allow_execution(context_for("analyst"), "list_capabilities")
    assert isinstance(allowed, PolicyDecision)
    denied = policy.authorize_effect(context_for("analyst"), "compute_privately")  # no permit
    assert not denied.allowed
    monkeypatch.setattr(policy, "allow_execution", lambda ctx, name: allowed)
    monkeypatch.setattr(policy, "authorize_effect", lambda ctx, name: denied)
    assert service.would_allow(context_for("analyst"), "store_artifact", {}) is False
    monkeypatch.setattr(policy, "authorize_effect", lambda ctx, name: allowed)
    assert service.would_allow(context_for("analyst"), "store_artifact", {}) is True
