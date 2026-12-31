"""Writes are authorized on their own (stabilization R05), against the real stack.

Before the fix, tools that create, change or delete private state (submit a job, store or delete
an artifact, index or delete a document, run a workflow or agent) were checked only as
"may this person run it" (``allow_execution``); ``authorize_effect`` existed but was called only
by the console playground, and no policy could permit it. Now a write needs its own permit
(``private_writes_v1``), checked at discovery, at every call and at every job attempt, so write
authority can be withheld or revoked without touching reads, execution or releases.

Each test removes only the write permit and shows that writes stop while reads keep working.
"""

from __future__ import annotations

import base64
import secrets
import shutil
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from pel_core.cli import revoke_grant
from pel_core.gateway.app import build_real_gateway
from pel_core.jobs import PostgresJobStore
from pel_core.policy import PolicySet, load_policy_set
from pel_core.registry.access import access_capabilities
from pel_core.registry.agents import apply_code_change_capability
from pel_core.registry.analysis import ANALYSIS_CAPABILITIES, EMBEDDING_CAPABILITIES
from pel_core.registry.artifacts import ARTIFACT_CAPABILITIES
from pel_core.registry.automation import AUTOMATION_CAPABILITIES
from pel_core.registry.backends import BACKEND_CAPABILITIES, SUITE_CAPABILITIES
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.registry.collections import COLLECTION_CAPABILITIES
from pel_core.registry.documents import DOCUMENT_CAPABILITIES
from pel_core.registry.egress_tools import SEND_AGENT_NOTIFICATION
from pel_core.registry.jobs import (
    IMAGE_GENERATION_CAPABILITIES,
    INFERENCE_CAPABILITIES,
    JOB_CAPABILITIES,
    PLANNER_CAPABILITIES,
    VISION_CAPABILITIES,
)
from pel_core.registry.knowledge import KNOWLEDGE_CAPABILITIES
from pel_core.registry.live_vision import LIVE_VISION_CAPABILITIES
from pel_core.registry.presentations import EXTRACT_PRESENTATION
from pel_core.registry.private_api import private_api_capabilities
from pel_core.registry.recorded_video import RECORDED_VIDEO_CAPABILITIES
from pel_core.registry.schedules import schedule_capabilities
from pel_core.registry.speech import SPEECH_CAPABILITIES
from pel_core.registry.video import VIDEO_CAPABILITIES
from pel_core.schemas import CapabilityDefinition, SideEffectClass
from pel_core.settings import Settings
from tests.conftest import POLICY_DIR
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p3_grants import LEASE, ShiftClock, issuer_for, owner

pytestmark = pytest.mark.services
WRITE_POLICY = "private_writes_v1"
TEXT_ARTIFACT = {
    "media_type": "text/plain",
    "content_base64": base64.b64encode(b"stabilization R05").decode(),
}


@pytest.fixture
def no_write_policies(tmp_path: Path) -> Path:
    target = tmp_path / "policies"
    shutil.copytree(POLICY_DIR, target)
    (target / f"{WRITE_POLICY}.toml").unlink()
    return target


@pytest.fixture
def live_without_writes(real_settings: Settings, no_write_policies: Path) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"policy_dir": no_write_policies})
    yield from serve(build_real_gateway(settings), settings)


def _tools(live: LiveReal, token: str) -> list[str]:
    listing = live.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token).json()
    return [tool["name"] for tool in listing["result"]["tools"]]


def test_without_a_write_permit_writes_are_hidden_and_refused(
    live_without_writes: LiveReal, tokens: Tokens
) -> None:
    analyst = tokens.password("pel-test-runner", "analyst-a")
    names = _tools(live_without_writes, analyst)
    for write in ("submit_mock_task", "store_artifact", "delete_artifact", "cancel_job"):
        assert write not in names, write
    for read in ("list_capabilities", "compute_privately", "list_artifacts", "get_job_status"):
        assert read in names, read
    refused = live_without_writes.call(analyst, "store_artifact", TEXT_ARTIFACT)
    assert refused["isError"] is True
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    refused = live_without_writes.call(analyst, "submit_mock_task", {"duration_ms": 10, "value": 1})
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    # Reads still work for the same person with the same token.
    listed = live_without_writes.call(analyst, "list_artifacts", {})
    assert listed.get("isError") is not True
    average = live_without_writes.call(
        analyst, "compute_privately",
        {"resource": "finance_db", "operation": "calculate_average",
         "parameters": {"field": "salary_usd", "department": "engineering"}},
    )  # fmt: skip
    assert average.get("isError") is not True


def test_with_the_write_permit_the_same_write_succeeds(live_real: LiveReal, tokens: Tokens) -> None:
    analyst = tokens.password("pel-test-runner", "analyst-a")
    assert "store_artifact" in _tools(live_real, analyst)
    stored = live_real.call(analyst, "store_artifact", TEXT_ARTIFACT)
    assert stored.get("isError") is not True
    artifact = stored["structuredContent"]["artifact_id"]
    assert (
        live_real.call(analyst, "delete_artifact", {"artifact_id": artifact}).get("isError")
        is not True
    )


def test_a_queued_job_stops_when_write_authority_is_withdrawn(
    app_engine: Engine, migrator: Engine
) -> None:
    clock = ShiftClock()
    store = PostgresJobStore(app_engine, clock)
    store.submit(
        owner(), "mock_long_task", {"duration_ms": 20, "value": secrets.randbelow(10**6)},
        side_effect="none", idempotency_key=f"r05-{secrets.token_hex(8)}",
    )  # fmt: skip
    job = store.claim("worker-r05", ["mock_long_task"], LEASE)
    assert job is not None
    full = load_policy_set(POLICY_DIR)
    assert issuer_for(app_engine, clock, full).issue(job, LEASE) is not None
    without = PolicySet(tuple(d for d in full.documents if d.id != WRITE_POLICY))
    assert issuer_for(app_engine, clock, without).issue(job, LEASE) is None  # no grant, no run
    store.request_cancel(owner(), job.id)


def test_every_write_capability_is_covered_by_the_write_permit() -> None:
    """A new write tool cannot slip in unchecked: if it is executable it needs a write permit."""
    documents = {d.id: d for d in load_policy_set(POLICY_DIR).documents}
    writable = set(documents[WRITE_POLICY].capabilities)
    executable: set[str] = set()
    for document in documents.values():
        if document.effect == "permit" and "allow_execution" in {c.value for c in document.checks}:
            executable |= set(document.capabilities)
    definitions: tuple[CapabilityDefinition, ...] = (
        *BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES, *ARTIFACT_CAPABILITIES,
        *DOCUMENT_CAPABILITIES, *JOB_CAPABILITIES, *INFERENCE_CAPABILITIES,
        *VISION_CAPABILITIES, *PLANNER_CAPABILITIES, *IMAGE_GENERATION_CAPABILITIES,
    )  # fmt: skip
    # With the coder (ADR-0023), live vision (ADR-0024) and schedules (ADR-0025).
    definitions = (
        *definitions,
        apply_code_change_capability(),
        *LIVE_VISION_CAPABILITIES,
        EXTRACT_PRESENTATION,
        SEND_AGENT_NOTIFICATION,
        *schedule_capabilities({c.name: c.input_schema for c in definitions}),
        # F1 (ADR-0033): document reading, own-text embeddings, access requests
        *ANALYSIS_CAPABILITIES,
        *EMBEDDING_CAPABILITIES,
        *access_capabilities(["financial_reporting", "hr_case"]),
        # F2 (ADR-0034): the backend tools (two read-only, two suite jobs)
        *BACKEND_CAPABILITIES,
        *SUITE_CAPABILITIES,
        *COLLECTION_CAPABILITIES,  # ADR-0054, ADR-0056
        *KNOWLEDGE_CAPABILITIES,  # W3 (ADR-0037): two graph jobs, one read-only query
        *AUTOMATION_CAPABILITIES,  # N1 (ADR-0048): start and stop a browser task
        *VIDEO_CAPABILITIES,
        *RECORDED_VIDEO_CAPABILITIES,  # ADR-0051
        *private_api_capabilities({}),  # ADR-0052
        *SPEECH_CAPABILITIES,  # W3 (ADR-0038): two video jobs, one read-only listing
    )
    writes = {d.name for d in definitions if d.side_effect is not SideEffectClass.NONE}
    writes |= {"run_workflow", "run_agent"}  # built from templates and profiles at start-up
    assert writes & executable <= writable, sorted((writes & executable) - writable)
    assert writable <= writes, sorted(writable - writes)  # and nothing read-only is called a write


def test_a_release_audit_row_carries_its_events_own_time(
    live_real: LiveReal, tokens: Tokens, app_engine: Engine
) -> None:
    """Stabilization R27: the release path stored the committer's clock in the row's ``at``
    while the chained, signed body held the event's own time."""
    analyst = tokens.password("pel-test-runner", "analyst-a")
    released = live_real.call(analyst, "compute_privately", {
        "resource": "finance_db", "operation": "count",
        "parameters": {"field": "salary_usd", "department": "engineering"}})  # fmt: skip
    receipt = released["structuredContent"]["release"]["receipt_id"]
    with app_engine.connect() as db:
        row = db.execute(text(
            "SELECT at, body_canonical::jsonb ->> 'at' AS body_at FROM pel.audit_events "
            "WHERE body_canonical::jsonb ->> 'receipt_id' = :r"), {"r": receipt}).one()  # fmt: skip
    assert row.at == datetime.fromisoformat(row.body_at.replace("Z", "+00:00"))


def test_health_and_readiness_answer_with_one_word(live_real: LiveReal) -> None:
    """Stabilization R32 (blueprint 11): minimal health and readiness, no detail, no token."""
    import httpx2

    base = live_real.url.rsplit("/mcp", 1)[0]
    with httpx2.Client(timeout=10) as http:
        health = http.get(f"{base}/healthz")
        ready = http.get(f"{base}/readyz")
    assert (health.status_code, health.json()) == (200, {"status": "ok"})
    assert (ready.status_code, ready.json()) == (200, {"ready": True})
    assert health.headers["cache-control"] == "no-store"


def test_the_owner_issues_a_grant_with_pelctl(
    live_real: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    """Owner decision R31: grants are issued with ``pelctl issue-grant`` only. Before, there was
    no command for it at all."""
    from pel_core.cli import issue_grant

    with migrator.connect() as db:
        for active in db.execute(text("SELECT id FROM pel.grants WHERE user_id = 'user-analyst-a' "
                                      "AND revoked_at IS NULL")).scalars().all():  # fmt: skip
            revoke_grant(migrator, active)
    analyst = tokens.password("pel-test-runner", "analyst-a")
    count = {"resource": "finance_db", "operation": "count",
             "parameters": {"field": "salary_usd", "department": "engineering"}}  # fmt: skip
    assert live_real.call(analyst, "compute_privately", count)["isError"] is True  # no grant
    grant_id = issue_grant(migrator, "user-analyst-a", "financial_reporting", 30, "owner")
    assert live_real.call(analyst, "compute_privately", count).get("isError") is not True
    with migrator.connect() as db:
        by = db.execute(text("SELECT approved_by FROM pel.grants WHERE id = :g"),
                        {"g": grant_id}).scalar_one()  # fmt: skip
    assert by == "pelctl:owner"
    for user, purpose, minutes in (("user-nobody", "financial_reporting", 30),
                                   ("user-analyst-a", "Bad Purpose", 30),
                                   ("user-analyst-a", "financial_reporting", 0),
                                   ("user-analyst-a", "financial_reporting", 100000)):  # fmt: skip
        with pytest.raises(ValueError, match=r"purpose|minutes|no active person"):
            issue_grant(migrator, user, purpose, minutes, "owner")
