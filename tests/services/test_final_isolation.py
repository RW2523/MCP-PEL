"""Final isolation sweep over HTTP: real Keycloak tokens, PostgreSQL, Cedar, the job system, the
managed viewer and the operator console. Models and the internet are the fakes the per-phase
service tests use; data is synthetic.

Each test asks one question the per-phase tests left open: can a second person in the same tenant,
a person in another tenant, or a delegated agent reach, change, approve or apply something that
belongs to someone else? Every refusal must look like "nothing there" and change nothing.

Synthetic people: analyst-a, employee-a and hr-admin-a are tenant A; analyst-b is tenant B
(client ``pel-test-runner-b``); agent-ext-1 is an agent sponsored by employee-a.
"""

from __future__ import annotations

import base64
import json
import secrets
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.cli import decide_approval, revoke_grant, set_role
from pel_core.clock import utc_now
from pel_core.console.server import ConsoleServer, build_console
from pel_core.gateway.app import build_real_gateway
from pel_core.media import PPTX
from pel_core.notifications import text_digest
from pel_core.schemas import TrustedContext
from pel_core.settings import Settings
from pel_core.synthetic import TENANT_A
from tests.pngtools import solid
from tests.pptxtools import deck
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_e3_coder import SESSION, apply, code, coder_gateway, registry
from tests.services.test_e4_live_vision import REPLY, start, wait_running
from tests.services.test_e4_live_vision import settle as settle_session
from tests.services.test_e5b_egress import FakeOllama, Internet, owner_files
from tests.services.test_p5_vision import LOCK, FakeVision
from tests.services.test_p7_agents import FakePlanner, names
from tests.services.test_p8_console import Browser
from tests.services.test_p8_viewer import Person
from tests.services.test_p8_viewer import store as store_artifact
from tests.unit.test_e3_coder import BASE_FILES, git, make_repo

pytestmark = pytest.mark.services

ANALYST, EMPLOYEE = "user-analyst-a", "user-employee-a"
TENANT_B = "tenant-synth-b"
RUNNER, RUNNER_B = "pel-test-runner", "pel-test-runner-b"
NO_SUCH_JOB = "job-" + "0" * 32
NO_SUCH_CHANGE = "chg-" + "0" * 32
TEXT = {"prompt": "Write one sentence about lighthouses.", "max_tokens": 32}


def code_of(out: dict[str, Any]) -> str | None:
    body = out.get("structuredContent") or {}
    return body.get("code")


def refusal(out: dict[str, Any]) -> dict[str, Any]:
    """What a refused call shows (code, message, review id), to compare with a call on an id that
    does not exist: the two must be indistinguishable."""
    assert out.get("isError") is True, out
    return dict(out["structuredContent"])


def ollama_adapter(transport: Any) -> OllamaAdapter:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    return OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(transport), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip


def count(engine: Engine, sql: str, **params: Any) -> int:
    with engine.connect() as db:
        return int(db.execute(text(sql), params).scalar_one())


# --- 1. Code changes: a second developer in the same tenant, and another tenant ---------------


@pytest.fixture
def two_developers(migrator: Engine) -> Iterator[tuple[str, str]]:
    """analyst-a and employee-a both hold ``developer`` and are both listed for the repository."""
    set_role(migrator, ANALYST, "developer", add=True)
    set_role(migrator, EMPLOYEE, "developer", add=True)
    try:
        yield ANALYST, EMPLOYEE
    finally:
        set_role(migrator, EMPLOYEE, "developer", add=False)
        set_role(migrator, ANALYST, "developer", add=False)


@pytest.fixture
def coder_repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path / "work", BASE_FILES)


@pytest.fixture
def coder_live(
    real_settings: Settings, tmp_path: Path, coder_repo: Path, two_developers: tuple[str, str]
) -> Iterator[tuple[LiveReal, FakePlanner]]:
    planner = FakePlanner()
    listed = registry(tmp_path, coder_repo, users=json.dumps(list(two_developers)))
    gateway = coder_gateway(real_settings, planner, tmp_path, listed)
    for live in serve(gateway, real_settings):
        yield live, planner


def test_a_second_developer_cannot_see_approve_or_apply_anothers_change(
    coder_live: tuple[LiveReal, FakePlanner],
    tokens: Tokens,
    coder_repo: Path,
    migrator: Engine,
    app_engine: Engine,
) -> None:
    live, planner = coder_live
    mine = tokens.password(RUNNER, "analyst-a")
    colleague = tokens.password(RUNNER, "employee-a")
    # Both are developers listed for the repository: the colleague really is offered the coder.
    assert "apply_code_change" in names(live, colleague)
    planner.actions = list(SESSION)
    body = code(live, mine)
    assert body["state"] == "succeeded", body
    change = body["result"]["change"]["change_id"]
    # The colleague cannot read the job that proposed it, nor its result (the diff).
    for tool in ("get_job_status", "get_job_result"):
        theirs = live.call(colleague, tool, {"job_id": body["job_id"]})
        nobodys = live.call(colleague, tool, {"job_id": NO_SUCH_JOB})
        assert refusal(theirs) == refusal(nobodys), tool
        assert "diff" not in json.dumps(theirs)
    # Applying it looks exactly like applying a change that does not exist, and asks for nothing.
    pending = count(app_engine, "SELECT count(*) FROM pel.approvals WHERE user_id = :u", u=EMPLOYEE)
    theirs = live.call(colleague, "apply_code_change", {"change_id": change})
    nobodys = live.call(colleague, "apply_code_change", {"change_id": NO_SUCH_CHANGE})
    assert refusal(theirs) == refusal(nobodys)
    assert code_of(theirs) == "POLICY_DENIED"
    assert theirs["structuredContent"].get("review_id") is None
    assert count(app_engine, "SELECT count(*) FROM pel.approvals WHERE user_id = :u",
                 u=EMPLOYEE) == pending  # fmt: skip
    # The owner asks, the operator approves: the approval is still the owner's alone.
    review = apply(live, mine, change)["review_id"]
    assert decide_approval(migrator, review, "approved", "owner.test")
    after = live.call(colleague, "apply_code_change", {"change_id": change, "wait_seconds": 5})
    assert refusal(after) == refusal(nobodys)
    with app_engine.connect() as db:
        used = db.execute(text("SELECT used_at, used_job_id FROM pel.approvals WHERE id = :a"),
                          {"a": review}).one()  # fmt: skip
        status = db.execute(text("SELECT status, apply_job_id FROM pel.code_changes "
                                 "WHERE id = :c"), {"c": change}).one()  # fmt: skip
        jobs = db.execute(text("SELECT count(*) FROM pel.jobs WHERE user_id = :u AND "
                               "capability = 'apply_code_change'"), {"u": EMPLOYEE}).scalar_one()  # fmt: skip
    assert tuple(used) == (None, None)  # the colleague's call never consumed it
    assert tuple(status) == ("proposed", None)
    assert jobs == 0
    assert git(coder_repo, "branch", "--list", "pel-coder/*") == ""
    # Another tenant: the coder is not even offered, and the change looks like none.
    other = tokens.password(RUNNER_B, "analyst-b")
    assert "apply_code_change" not in names(live, other)
    assert code_of(live.call(other, "apply_code_change", {"change_id": change})) == (
        "POLICY_DENIED"
    )
    # A delegated agent (sponsored by the colleague) gets nothing either.
    agent = tokens.agent()
    assert "apply_code_change" not in names(live, agent)
    assert code_of(live.call(agent, "apply_code_change", {"change_id": change})) == (
        "POLICY_DENIED"
    )
    # The owner still applies it, once.
    applied = apply(live, mine, change)
    assert applied["state"] == "succeeded", applied
    assert git(coder_repo, "branch", "--list", "pel-coder/*").strip() == f"pel-coder/{change}"


# --- 2, 3 and 4: one gateway with local inference, the viewer and live vision -----------------


@pytest.fixture
def vision_live(real_settings: Settings) -> Iterator[LiveReal]:
    fake = FakeVision()
    fake.reply = REPLY
    settings = real_settings.model_copy(update={"enable_viewer": True, "enable_live_vision": True})
    gateway = build_real_gateway(settings, adapters={"ollama": ollama_adapter(fake)})
    yield from serve(gateway, real_settings)


@pytest.fixture
def only_developer(migrator: Engine) -> Iterator[str]:
    """employee-a with ``developer`` instead of ``employee``: allowed to schedule, but not allowed
    ``generate_text`` itself (local_inference_v1 does not name the developer role)."""
    with migrator.begin() as db:
        db.execute(text("DELETE FROM pel.user_roles WHERE user_id = :u AND role = 'employee'"),
                   {"u": EMPLOYEE})  # fmt: skip
    set_role(migrator, EMPLOYEE, "developer", add=True)
    try:
        yield EMPLOYEE
    finally:
        set_role(migrator, EMPLOYEE, "developer", add=False)
        with migrator.begin() as db:
            db.execute(text("INSERT INTO pel.user_roles (user_id, role) VALUES (:u, 'employee') "
                            "ON CONFLICT DO NOTHING"), {"u": EMPLOYEE})  # fmt: skip


def schedule(live: LiveReal, token: str, **arguments: Any) -> dict[str, Any]:
    body = {"capability": "generate_text", "arguments": TEXT, "every_minutes": 15, **arguments}
    return live.call(token, "schedule_task", body)


def schedules_of(engine: Engine, user: str) -> int:
    return count(engine, "SELECT count(*) FROM pel.schedules WHERE user_id = :u", u=user)


def test_scheduling_work_the_person_may_not_run_is_refused(
    vision_live: LiveReal,
    tokens: Tokens,
    migrator: Engine,
    app_engine: Engine,
    only_developer: str,
) -> None:
    new_grant(migrator, only_developer)  # a live grant: only the permission is missing
    token = tokens.password(RUNNER, "employee-a")
    offered = names(vision_live, token)
    assert "schedule_task" in offered  # scheduling itself is permitted for developers
    assert "generate_text" not in offered  # the work is not
    assert code_of(vision_live.call(token, "generate_text", TEXT)) == "POLICY_DENIED"
    before = schedules_of(app_engine, only_developer)
    refused = schedule(vision_live, token)
    assert code_of(refused) == "POLICY_DENIED", refused
    assert schedules_of(app_engine, only_developer) == before


def test_another_tenant_cannot_see_or_cancel_a_schedule(
    vision_live: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    new_grant(migrator, ANALYST)
    new_grant(migrator, "user-analyst-b")
    mine = tokens.password(RUNNER, "analyst-a")
    made = schedule(vision_live, mine)["structuredContent"]
    assert made["status"] == "active", made
    try:
        other = tokens.password(RUNNER_B, "analyst-b")
        listed = vision_live.call(other, "list_schedules", {})["structuredContent"]["schedules"]
        assert made["schedule_id"] not in {s["schedule_id"] for s in listed}
        theirs = vision_live.call(other, "cancel_schedule", {"schedule_id": made["schedule_id"]})
        nobodys = vision_live.call(other, "cancel_schedule", {"schedule_id": "sch-" + "0" * 32})
        assert refusal(theirs) == refusal(nobodys)
        assert code_of(theirs) == "POLICY_DENIED"
        with app_engine.connect() as db:
            row = db.execute(text("SELECT status, ended_reason FROM pel.schedules WHERE id = :s"),
                             {"s": made["schedule_id"]}).one()  # fmt: skip
        assert tuple(row) == ("active", None)
    finally:
        ended = vision_live.call(mine, "cancel_schedule", {"schedule_id": made["schedule_id"]})
        assert ended["structuredContent"]["status"] == "ended"


def test_a_delegated_agent_cannot_make_a_schedule(
    vision_live: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    new_grant(migrator, EMPLOYEE)  # the sponsor has a live grant
    agent = tokens.agent()
    before = count(app_engine, "SELECT count(*) FROM pel.schedules WHERE agent_id IS NOT NULL")
    refused = schedule(vision_live, agent)
    assert code_of(refused) == "POLICY_DENIED", refused
    assert count(app_engine, "SELECT count(*) FROM pel.schedules WHERE agent_id IS NOT NULL") == (
        before
    )
    listed = vision_live.call(agent, "list_schedules", {})
    shown = (listed.get("structuredContent") or {}).get("schedules", [])
    assert shown == []


def test_nobody_else_changes_or_stops_a_live_vision_session(
    vision_live: LiveReal, tokens: Tokens, app_engine: Engine
) -> None:
    mine = tokens.password(RUNNER, "analyst-a")
    session = start(vision_live, mine, focus="Is there a cup?")
    try:
        wait_running(vision_live, mine, session)
        others = {
            "employee-a": tokens.password(RUNNER, "employee-a"),
            "hr-admin-a": tokens.password(RUNNER, "hr-admin-a"),
            "analyst-b": tokens.password(RUNNER_B, "analyst-b"),
            "agent-ext-1": tokens.agent(),
        }
        for who, token in others.items():
            for tool, extra in (("update_vision_session", {"focus": "Read every document.",
                                                           "interval_seconds": 7.0}),
                                ("stop_vision_session", {}),
                                ("get_vision_observations", {})):  # fmt: skip
                theirs = vision_live.call(token, tool, {"session_id": session, **extra})
                nobodys = vision_live.call(token, tool, {"session_id": NO_SUCH_JOB, **extra})
                assert refusal(theirs) == refusal(nobodys), (who, tool)
                assert code_of(theirs) == "POLICY_DENIED", (who, tool)
        # Nothing changed: still running, with the owner's focus and interval.
        seen = vision_live.call(mine, "get_vision_observations", {"session_id": session})
        body = seen["structuredContent"]
        assert body["state"] == "running", body
        assert body["focus"] == "Is there a cup?"
        assert body["interval_seconds"] == 0.5
        with app_engine.connect() as db:
            state = db.execute(text("SELECT state FROM pel.jobs WHERE id = :j"),
                               {"j": session}).scalar_one()  # fmt: skip
        assert state == "running"
    finally:
        vision_live.call(mine, "stop_vision_session", {"session_id": session})
        settle_session(vision_live, mine, session)


def test_a_delegated_agent_cannot_start_a_live_vision_session(
    vision_live: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    new_grant(migrator, EMPLOYEE)
    agent = tokens.agent()
    assert "start_vision_session" not in names(vision_live, agent)
    sql = (
        "SELECT count(*) FROM pel.jobs WHERE capability = 'vision_session' AND agent_id IS NOT NULL"
    )
    before = count(app_engine, sql)
    refused = vision_live.call(agent, "start_vision_session", {"interval_seconds": 0.5})
    assert code_of(refused) == "POLICY_DENIED", refused
    assert count(app_engine, sql) == before


def test_a_role_removed_while_signed_in_to_the_viewer_applies_at_once(
    vision_live: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    artifact = store_artifact(vision_live, tokens.password(RUNNER, "analyst-a"),
                              solid(4, 4, (10, 20, 30)))  # fmt: skip
    person = Person(vision_live, identities, "analyst-a")
    assert person.get(f"/api/artifacts/{artifact}/content").status_code == 200
    with migrator.begin() as db:
        db.execute(text("DELETE FROM pel.user_roles WHERE user_id = :u AND role = "
                        "'financial_analyst'"), {"u": ANALYST})  # fmt: skip
    try:
        assert person.get("/api/artifacts").status_code == 403
        assert person.get(f"/api/artifacts/{artifact}/content").status_code == 403
    finally:
        with migrator.begin() as db:
            db.execute(text("INSERT INTO pel.user_roles (user_id, role) VALUES (:u, "
                            "'financial_analyst') ON CONFLICT DO NOTHING"), {"u": ANALYST})  # fmt: skip
    assert person.get(f"/api/artifacts/{artifact}/content").status_code == 200
    vision_live.call(tokens.password(RUNNER, "analyst-a"), "delete_artifact",
                     {"artifact_id": artifact})  # fmt: skip


def test_a_device_revoked_while_signed_in_to_the_viewer_applies_at_once(
    vision_live: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    artifact = store_artifact(vision_live, tokens.password(RUNNER, "analyst-a"),
                              solid(4, 4, (30, 20, 10)))  # fmt: skip
    person = Person(vision_live, identities, "analyst-a")
    assert person.get("/api/artifacts").status_code == 200
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.clients SET revoked_at = now() "
                        "WHERE client_id = 'pel-viewer-test'"))  # fmt: skip
    try:
        listed = person.get("/api/artifacts")
        content = person.get(f"/api/artifacts/{artifact}/content")
        assert listed.status_code in {401, 403}, listed.status_code
        assert content.status_code in {401, 403}, content.status_code
        assert content.content[:8] != b"\x89PNG\r\n\x1a\n"
    finally:
        with migrator.begin() as db:
            db.execute(text("UPDATE pel.clients SET revoked_at = NULL "
                            "WHERE client_id = 'pel-viewer-test'"))  # fmt: skip
        vision_live.call(tokens.password(RUNNER, "analyst-a"), "delete_artifact",
                         {"artifact_id": artifact})  # fmt: skip
    # The revocation ended the viewer session itself: re-enrolling the device does not revive it.
    assert person.get("/api/artifacts").status_code == 401


def test_a_grant_revoked_while_signed_in_to_the_viewer_matches_the_mcp_tools(
    vision_live: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    """Private artifacts are not grant-bound: no artifact or viewer policy checks a grant, which
    bounds releases (the ledger), not a person's own files. So after a revocation the viewer must
    answer exactly as the MCP artifact tools do (measured 2026-12-22: both still allow the
    owner's own files), and still show nothing to anyone else."""
    grant = new_grant(migrator, ANALYST)
    token = tokens.password(RUNNER, "analyst-a")
    artifact = store_artifact(vision_live, token, solid(4, 4, (1, 99, 1)))
    person = Person(vision_live, identities, "analyst-a")
    assert person.get(f"/api/artifacts/{artifact}/content").status_code == 200
    revoke_grant(migrator, grant)
    try:
        viewer = person.get(f"/api/artifacts/{artifact}/content").status_code
        fresh = tokens.password(RUNNER, "analyst-a")
        described = vision_live.call(fresh, "list_artifacts", {})
        assert (viewer == 200) == (described.get("isError") is not True), (viewer, described)
        colleague = Person(vision_live, identities, "employee-a")
        assert colleague.get(f"/api/artifacts/{artifact}/content").status_code == 404
    finally:
        new_grant(migrator, ANALYST)
        vision_live.call(token, "delete_artifact", {"artifact_id": artifact})


# --- 6 and 8: approvals, presentations and egress tools ------------------------------------------


@pytest.fixture
def internet() -> Internet:
    return Internet()


@pytest.fixture
def egress_live(real_settings: Settings, internet: Internet, tmp_path: Path) -> Iterator[LiveReal]:
    egress, token = owner_files(tmp_path)  # the chat and calendar are analyst-a's
    settings = real_settings.model_copy(update={
        "enable_egress": True, "owner_egress": egress, "telegram_token_file": token})  # fmt: skip
    gateway = build_real_gateway(settings, adapters={"ollama": ollama_adapter(FakeOllama())},
                                 egress_network=(internet.resolve, internet.fetch))  # fmt: skip
    yield from serve(gateway, real_settings)


def owner_ctx(user: str, tenant: str, agent: str | None = None) -> TrustedContext:
    """Only the fields ``text_digest`` binds (tenant, user, agent)."""
    return cast(TrustedContext, SimpleNamespace(tenant_id=tenant, user_id=user, agent_id=agent))


def test_someone_elses_approval_for_my_exact_text_is_never_mine(
    egress_live: LiveReal, tokens: Tokens, internet: Internet, migrator: Engine
) -> None:
    """Approvals are found by owner and digest, never by id from the caller. Approved rows
    owned by another person, another tenant or a delegated agent, each carrying the very digest
    the owner's own send would use, must not let the owner's message out."""
    message = f"Reminder {secrets.token_hex(4)}: review the GB10 notes."
    digest = text_digest(message, owner_ctx(ANALYST, TENANT_A))
    now = utc_now()
    forged: list[str] = []
    with migrator.begin() as db:
        for tenant, user, agent in ((TENANT_A, EMPLOYEE, None), (TENANT_B, "user-analyst-b", None),
                                    (TENANT_A, "svc-agent-ext-1", "agent-ext-1"),
                                    (TENANT_A, ANALYST, "agent-ext-1")):  # fmt: skip
            approval = f"apr-{secrets.token_hex(16)}"
            db.execute(text(
                "INSERT INTO pel.approvals (id, tenant_id, user_id, agent_id, plan_digest, scope, "
                "requested_at, expires_at, decision, decided_by, decided_at) VALUES (:id, :t, :u, "
                ":a, :d, CAST(:s AS jsonb), :now, :until, 'approved', 'owner.test', :now)"
            ), {"id": approval, "t": tenant, "u": user, "a": agent, "d": digest,
                "s": json.dumps({"action": "send_agent_notification", "text": message}),
                "now": now, "until": now + timedelta(minutes=30)})  # fmt: skip
            forged.append(approval)
    mine = tokens.password(RUNNER, "analyst-a")
    try:
        first = egress_live.call(mine, "send_agent_notification", {"text": message})
        assert code_of(first) == "APPROVAL_REQUIRED", first
        assert first["structuredContent"]["review_id"] not in forged
        assert internet.sent == []
        # Nobody else can send it through the owner's chat with their own approved row either.
        for token in (tokens.password(RUNNER, "employee-a"), tokens.password(RUNNER_B, "analyst-b"),
                      tokens.agent()):  # fmt: skip
            refused = egress_live.call(token, "send_agent_notification", {"text": message})
            assert code_of(refused) == "POLICY_DENIED", refused
        assert internet.sent == []
        with migrator.connect() as db:
            used = db.execute(text("SELECT count(*) FROM pel.approvals WHERE id = ANY(:ids) AND "
                                   "(used_at IS NOT NULL OR uses > 0)"), {"ids": forged}).scalar_one()  # fmt: skip
        assert used == 0
    finally:
        with migrator.begin() as db:
            db.execute(text("DELETE FROM pel.approvals WHERE id = ANY(:ids) OR (user_id = :u AND "
                            "plan_digest = :d AND used_at IS NULL)"),
                       {"ids": forged, "u": ANALYST, "d": digest})  # fmt: skip


def test_presentations_are_refused_to_another_tenant_and_to_an_agent(
    egress_live: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    mine = tokens.password(RUNNER, "analyst-a")
    stored = egress_live.call(mine, "store_artifact", {
        "media_type": PPTX, "label": "L2",
        "content_base64": base64.b64encode(deck([("Plan", "Ship in March.", "")])).decode(),
    })["structuredContent"]  # fmt: skip
    artifact = stored["artifact_id"]
    new_grant(migrator, EMPLOYEE)
    for token in (tokens.password(RUNNER_B, "analyst-b"), tokens.agent()):
        theirs = egress_live.call(token, "extract_presentation", {"artifact_id": artifact})
        nobodys = egress_live.call(token, "extract_presentation",
                                   {"artifact_id": "art-" + "0" * 32})  # fmt: skip
        assert code_of(theirs) == "POLICY_DENIED", theirs
        assert refusal(theirs) == refusal(nobodys)
        assert "Ship in March" not in json.dumps(theirs)
    owned = egress_live.call(mine, "extract_presentation", {"artifact_id": artifact})
    assert owned.get("isError") is not True, owned
    egress_live.call(mine, "delete_artifact", {"artifact_id": artifact})


def test_egress_tools_are_not_offered_to_a_delegated_agent_or_used_across_tenants(
    egress_live: LiveReal, tokens: Tokens, internet: Internet, migrator: Engine
) -> None:
    new_grant(migrator, EMPLOYEE)
    agent = tokens.agent()
    offered = set(names(egress_live, agent))
    assert not offered & {"read_news_feeds", "propose_meeting_times", "send_agent_notification"}
    for tool, arguments in (("read_news_feeds", {"max_items": 5}),
                            ("propose_meeting_times", {"timezone": "Europe/Berlin"}),
                            ("send_agent_notification", {"text": "hello"})):  # fmt: skip
        refused = egress_live.call(agent, tool, arguments)
        assert code_of(refused) == "POLICY_DENIED", (tool, refused)
    other = tokens.password(RUNNER_B, "analyst-b")
    for tool, arguments in (("propose_meeting_times", {"timezone": "Europe/Berlin"}),
                            ("send_agent_notification", {"text": "hello"})):  # fmt: skip
        refused = egress_live.call(other, tool, arguments)
        assert code_of(refused) == "POLICY_DENIED", (tool, refused)
    assert internet.sent == []
    assert not internet.requests  # nothing reached a destination on their behalf


# --- 7. Console revocation across tenants, with real ids ----------------------------------------


@pytest.fixture
def console(real_settings: Settings) -> Iterator[ConsoleServer]:
    built = build_console(real_settings, static_dir=None)
    yield built
    built.close()


def test_the_console_cannot_revoke_another_tenants_real_grant_or_device(
    console: ConsoleServer, identities: dict[str, Any], migrator: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-b")  # a real, live grant of tenant B
    device = f"pel-device-final-{secrets.token_hex(3)}"
    with migrator.begin() as db:
        db.execute(text(
            "INSERT INTO pel.clients (client_id, tenant_id, kind, device_id, enrolled, "
            "recipient_profile) VALUES (:c, :t, 'device', :c, true, 'external_safe')"
        ), {"c": device, "t": TENANT_B})  # fmt: skip
    try:
        operator = Browser(console, identities, "operator-a")  # tenant A's operator
        listing = operator.http.get("/api/v1/registry").json()
        assert grant not in {g["grant_id"] for g in listing["grants"]}
        assert device not in {d["client_id"] for d in listing["devices"]}
        assert "user-analyst-b" not in {p["user_id"] for p in listing["people"]}
        for path in (f"/api/v1/grants/{grant}/revoke", f"/api/v1/devices/{device}/revoke",
                     "/api/v1/devices/pel-test-runner-b/revoke"):  # fmt: skip
            response = operator.post(path, {})
            assert response.status_code == 404, (path, response.status_code)
        with migrator.connect() as db:
            grant_revoked = db.execute(text("SELECT revoked_at FROM pel.grants WHERE id = :g"),
                                       {"g": grant}).scalar_one()  # fmt: skip
            devices_revoked = db.execute(text(
                "SELECT count(*) FROM pel.clients WHERE client_id IN (:c, 'pel-test-runner-b') "
                "AND revoked_at IS NOT NULL"), {"c": device}).scalar_one()  # fmt: skip
        assert grant_revoked is None
        assert devices_revoked == 0
    finally:
        with migrator.begin() as db:
            db.execute(text("DELETE FROM pel.clients WHERE client_id = :c"), {"c": device})
