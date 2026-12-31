"""F1 self-service tools (ADR-0033): each answers only about the caller, through the gateway's one
authorization path, in closed shapes. Test mode: Cedar, the in-memory ledger and real receipts."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import POLICY_DIR

from pel_core.adapters.comfyui import CHECKPOINT
from pel_core.audit import AuditLog
from pel_core.errors import PelError
from pel_core.gateway.app import DevGateway
from pel_core.gateway.self_service_tools import MemorySources, SelfServiceTools
from pel_core.gateway.service import GatewayService
from pel_core.guard import ReleaseGuard
from pel_core.jobs.documents import EMBEDDING_MODEL
from pel_core.ledger import MemoryReleaseCommitter
from pel_core.models import MODELS
from pel_core.policy import CedarPolicyEngine, load_policy_set
from pel_core.receipts import ReceiptSigner
from pel_core.registry import CapabilityRegistry
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.registry.self_service import SELF_SERVICE_CAPABILITIES
from pel_core.runtime.aggregate import SyntheticFinanceStore
from pel_core.schemas import ErrorCode, TrustedContext

REPO = Path(__file__).resolve().parents[2]
ContextFor = Callable[[str], TrustedContext]
AVERAGE = {
    "operation": "calculate_average",
    "resource": "finance_db",
    "parameters": {"field": "salary_usd", "department": "engineering"},
}


class Built:
    def __init__(self, service: GatewayService, committer: MemoryReleaseCommitter,
                 stop: list[bool]) -> None:  # fmt: skip
        self.service = service
        self.committer = committer
        self.stop = stop
        self.sources: MemorySources | None = None

    def call(self, ctx: TrustedContext, name: str, arguments: Any = None) -> Any:
        return self.service.call(ctx, name, arguments or {})


@pytest.fixture
def built(
    gateway: DevGateway, clock: Any, open_store: Callable[..., SyntheticFinanceStore]
) -> Built:
    policies = load_policy_set(POLICY_DIR)
    policy = CedarPolicyEngine(policies, clock=clock)
    audit = AuditLog()
    committer = MemoryReleaseCommitter(ReceiptSigner.ephemeral(), audit, clock)
    stop = [False]
    sources = MemorySources(committer)
    tools = SelfServiceTools(
        policy, sources, {committer.signer.key_id: committer.signer.public_key},
        emergency_stop=lambda: stop[0],
    )  # fmt: skip
    service = GatewayService(
        registry=CapabilityRegistry(
            (*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES, *SELF_SERVICE_CAPABILITIES)
        ),
        policy=policy, store=open_store(), release_guard=ReleaseGuard(clock), committer=committer,
        audit=audit, clock=clock, policy_hash=policies.hash, self_service=tools,
    )  # fmt: skip
    made = Built(service, committer, stop)
    made.sources = sources
    return made


# --- the model list is the deployment's ---------------------------------------------------


def test_the_model_list_matches_what_the_deployment_runs() -> None:
    lock = json.loads((REPO / "deploy/model-profiles/ollama-models.lock.json").read_text())
    ollama = {m.id for m in MODELS if m.application == "ollama"}
    assert ollama == set(lock["models"])
    assert EMBEDDING_MODEL in ollama
    for entry, profile in (
        ("Qwen4-35B-A3B-FP8", "qwen4-35b-a3b-fp8.sh"),
        ("Qwen3.6-35B-A3B-FP8", "qwen36-35b-a3b-fp8.sh"),
    ):
        assert f"models/{entry}" in (REPO / "deploy/model-profiles" / profile).read_text()
    comfy_lock = json.loads((REPO / "deploy/model-profiles/comfyui-models.lock.json").read_text())
    assert "wan2.2_ti2v_5B_fp16.safetensors" in comfy_lock["video"]  # W3 (ADR-0038)
    assert {m.id for m in MODELS if m.application == "comfyui"} == {
        CHECKPOINT.removesuffix(".safetensors"), "Wan2.2-TI2V-5B"}  # fmt: skip
    assert len({m.id for m in MODELS}) == len(MODELS)


# --- get_my_permissions ----------------------------------------------------------------------


def test_permissions_describe_the_caller_and_their_tools_only(
    built: Built, context_for: ContextFor
) -> None:
    analyst = context_for("analyst")
    mine = built.call(analyst, "get_my_permissions")
    assert mine["user_id"] == analyst.user_id
    assert mine["tenant_id"] == analyst.tenant_id
    assert mine["purpose"] == analyst.purpose
    names = {t["name"] for t in mine["tools"]}
    assert {"compute_privately", "get_my_permissions", "get_disclosure_status"} <= names
    assert all(t["kind"] == "read-only" for t in mine["tools"])
    employee = built.call(context_for("employee"), "get_my_permissions")
    assert "compute_privately" not in {t["name"] for t in employee["tools"]}
    assert analyst.user_id not in json.dumps(employee)  # nothing about anyone else


def test_an_unenrolled_device_cannot_ask_at_all(built: Built, context_for: ContextFor) -> None:
    with pytest.raises(PelError) as caught:
        built.call(context_for("analyst_unenrolled_device"), "get_my_permissions")
    assert caught.value.code is ErrorCode.POLICY_DENIED


# --- get_disclosure_status -------------------------------------------------------------------


def test_disclosure_status_counts_this_grant_and_follows_the_ledger(
    built: Built, context_for: ContextFor
) -> None:
    analyst = context_for("analyst")
    before = built.call(analyst, "get_disclosure_status")
    assert before["grant_id"] == analyst.grant_id
    aggregate = next(r for r in before["releases"] if r["tool"] == "compute_privately")
    assert aggregate == {
        "tool": "compute_privately", "resource": "finance_db", "format": "aggregate",
        "policy_id": "financial_reporting_v1", "minimum_group_size": 10,
        "releases_per_grant": 50, "used_by_this_grant": 0, "remaining": 50,
        "yes_no_per_cohort": None,
    }  # fmt: skip
    built.call(analyst, "compute_privately", AVERAGE)
    after = built.call(analyst, "get_disclosure_status")
    aggregate = next(r for r in after["releases"] if r["tool"] == "compute_privately")
    assert (aggregate["used_by_this_grant"], aggregate["remaining"]) == (1, 49)
    # Another tenant's analyst has spent nothing under their own grant.
    other = built.call(context_for("analyst_tenant_b"), "get_disclosure_status")
    assert all(r["used_by_this_grant"] == 0 for r in other["releases"])


def test_someone_without_a_release_policy_sees_no_limits(
    built: Built, context_for: ContextFor
) -> None:
    assert built.call(context_for("employee"), "get_disclosure_status")["releases"] == []


# --- verify_receipt ----------------------------------------------------------------------------


def test_a_receipt_verifies_with_and_without_its_response(
    built: Built, context_for: ContextFor
) -> None:
    analyst = context_for("analyst")
    released = built.call(analyst, "compute_privately", AVERAGE)
    receipt_id = released["release"]["receipt_id"]
    plain = built.call(analyst, "verify_receipt", {"receipt_id": receipt_id})
    assert plain["valid"] is True
    assert plain["problem"] is None
    assert plain["capability"] == "compute_privately"
    assert plain["policy_id"] == "financial_reporting_v1"
    assert plain["release_format"] == "aggregate"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", plain["issued_at"])
    assert plain["response_checked"] is False
    checked = built.call(
        analyst, "verify_receipt", {"receipt_id": receipt_id, "response_json": json.dumps(released)}
    )
    assert (checked["valid"], checked["response_checked"]) == (True, True)
    forged = json.loads(json.dumps(released))
    forged["result"]["value"] += 1
    bad = built.call(
        analyst, "verify_receipt", {"receipt_id": receipt_id, "response_json": json.dumps(forged)}
    )
    assert (bad["valid"], bad["problem"]) == (False, "response_mismatch")
    unreadable = built.call(
        analyst, "verify_receipt", {"receipt_id": receipt_id, "response_json": "[1, 2]"}
    )
    assert unreadable["problem"] == "response_unreadable"


def test_someone_elses_receipt_looks_like_none_at_all(
    built: Built, context_for: ContextFor
) -> None:
    released = built.call(context_for("analyst"), "compute_privately", AVERAGE)
    receipt_id = released["release"]["receipt_id"]
    other = context_for("analyst_tenant_b")
    theirs = built.call(other, "verify_receipt", {"receipt_id": receipt_id})
    missing = built.call(other, "verify_receipt", {"receipt_id": "rcpt-" + "0" * 32})
    assert {k: v for k, v in theirs.items() if k != "receipt_id"} == {
        k: v for k, v in missing.items() if k != "receipt_id"
    }
    assert theirs["problem"] == "not_found"


def test_a_tampered_stored_receipt_fails(built: Built, context_for: ContextFor) -> None:
    analyst = context_for("analyst")
    receipt_id = built.call(analyst, "compute_privately", AVERAGE)["release"]["receipt_id"]
    stored = built.committer.receipts[receipt_id]
    body = json.loads(stored.body_canonical)
    body["capability_version"] = "9.9.9"
    from pel_core.receipts.canonical import canonical_json

    built.committer.receipts[receipt_id] = type(stored)(
        stored.receipt_id, stored.key_id, canonical_json(body).decode(), stored.signature
    )
    answer = built.call(analyst, "verify_receipt", {"receipt_id": receipt_id})
    assert (answer["valid"], answer["problem"]) == (False, "bad_signature")


# --- models and system status (no model application in test mode) ------------------------


def test_without_model_applications_no_model_is_listed(
    built: Built, context_for: ContextFor
) -> None:
    analyst = context_for("analyst")
    assert built.call(analyst, "list_models") == {"models": []}
    status = built.call(analyst, "get_model_status", {"model": "qwen4:35b-a3b"})
    assert status == {"model": "qwen4:35b-a3b", "application": None, "state": "unavailable",
                      "reason": "not_found"}  # fmt: skip
    with pytest.raises(PelError) as caught:
        built.call(analyst, "get_model_status", {"model": "gpt-4o"})
    assert caught.value.code is ErrorCode.INVALID_SCHEMA


def test_system_status_names_only_the_callers_tools_and_the_emergency_stop(
    built: Built, context_for: ContextFor
) -> None:
    analyst = context_for("analyst")
    status = built.call(analyst, "get_system_status")
    assert status["state"] == "ok"
    assert status["emergency_stop"] is False
    assert {t["tool"] for t in status["tools"]} == {
        t["name"] for t in built.call(analyst, "get_my_permissions")["tools"]
    }
    built.stop[0] = True
    assert built.call(analyst, "get_system_status")["state"] == "stopped"


def test_every_self_service_tool_is_read_only_and_covered_by_the_policy() -> None:
    text = (REPO / "policies/self_service_v1.toml").read_text()
    for definition in SELF_SERVICE_CAPABILITIES:
        assert definition.side_effect.value == "none"
        assert f'"{definition.name}"' in text


# --- list_my_jobs and list_my_approvals (W4, ADR-0039) ----------------------------------------


def _sources(built: Built) -> MemorySources:
    assert built.sources is not None
    return built.sources


def test_job_history_is_the_callers_own_with_tool_names_and_no_content(
    built: Built, context_for: ContextFor
) -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    analyst = context_for("analyst")
    at = datetime(2026, 12, 24, 12, tzinfo=UTC)
    row = {"created_at": at, "updated_at": at, "attempts": 1, "request": {"prompt": "SECRET"}}
    _sources(built).jobs = [
        SimpleNamespace(id="job-" + "a" * 32, tenant_id=analyst.tenant_id, user_id=analyst.user_id,
                        capability="vision_session", state="succeeded", error_code=None, **row),
        SimpleNamespace(id="job-" + "b" * 32, tenant_id=analyst.tenant_id, user_id=analyst.user_id,
                        capability="generate_text", state="failed",
                        error_code="Not A Safe Code; DROP", **row),
        SimpleNamespace(id="job-" + "c" * 32, tenant_id=analyst.tenant_id, user_id="someone-else",
                        capability="ask", state="running", error_code=None, **row),
    ]  # fmt: skip
    jobs = built.call(analyst, "list_my_jobs")["jobs"]
    assert [j["job_id"][-1] for j in jobs] == ["a", "b"]  # someone else's job is not listed
    assert jobs[0]["tool"] == "start_vision_session"  # the tool, not the internal job name
    assert jobs[1]["error_code"] is None  # an unsafe code is not passed on
    assert "SECRET" not in str(jobs)
    assert set(jobs[0]) == {"job_id", "tool", "state", "created_at", "updated_at", "attempts",
                            "error_code"}  # fmt: skip


def test_approvals_show_kind_subject_and_state_only(built: Built, context_for: ContextFor) -> None:
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    analyst = context_for("analyst")
    now = datetime.now(UTC)
    base = {"tenant_id": analyst.tenant_id, "user_id": analyst.user_id, "requested_at": now,
            "decided_at": None, "uses": 0, "max_uses": 1, "action": None, "workflow": None,
            "repository": None, "used_at": None, "api": None}  # fmt: skip

    def row(n: str, **changes: Any) -> Any:
        return SimpleNamespace(**{**base, "id": "apr-" + n * 32, "decision": None,
                                  "expires_at": now + timedelta(hours=1), **changes})  # fmt: skip

    _sources(built).approvals = [
        row("1", workflow="department_brief_reviewed_v1"),
        row("2", action="apply_code_change", repository="demo_repo", decision="approved",
            decided_at=now),
        row("3", action="send_agent_notification", decision="denied", decided_at=now),
        row("4", workflow="news_digest_v1", expires_at=now - timedelta(minutes=1)),
        row("5", action="apply_code_change", repository="Bad Name!", decision="approved",
            decided_at=now, uses=1),
        row("6", action="something_else"),
    ]  # fmt: skip
    listed = built.call(analyst, "list_my_approvals")["approvals"]
    shown = [(a["kind"], a["subject"], a["state"]) for a in listed]
    assert shown == [
        ("workflow", "department_brief_reviewed_v1", "pending"),
        ("code_change", "demo_repo", "approved"),
        ("notification", "owner_chat", "denied"),
        ("workflow", "news_digest_v1", "expired"),
        ("code_change", None, "used"),  # an unexpected subject is not passed on
        ("other", None, "pending"),
    ]
    assert "text" not in str(listed)
    assert "inputs" not in str(listed)
    stranger = built.call(context_for("employee"), "list_my_approvals")
    assert stranger == {"approvals": []}
