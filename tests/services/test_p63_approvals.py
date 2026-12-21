"""P6.3 approvals: prepare → approve → commit, bound to the exact plan, decided only by an operator."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.approvals import ApprovalStore
from pel_core.cli import decide_approval
from pel_core.gateway.app import build_real_gateway
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.vector import QdrantStore
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_p5_documents import LOCK, TRAVEL, index
from tests.services.test_p6_workflows import Ollama

pytestmark = pytest.mark.services
WORKFLOW = "department_brief_reviewed_v1"


class HeldEmbeddings(Ollama):
    def __init__(self) -> None:
        super().__init__()
        self.embed_hold = threading.Event()
        self.embed_hold.set()
        self.embedding = threading.Event()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/embed" and b"search_query" in request.content:
            self.embedding.set()
            self.embed_hold.wait(timeout=30)
        return super().__call__(request)


@pytest.fixture
def ollama() -> HeldEmbeddings:
    return HeldEmbeddings()


@pytest.fixture
def live(real_settings: Settings, ollama: HeldEmbeddings) -> Iterator[LiveReal]:
    import secrets

    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(lock=LOCK, transport=httpx2.MockTransport(ollama),
                            profile=Path("/bin/true"),
                            manifest=manifest.model_copy(update={"resources": small}))  # fmt: skip
    vectors = QdrantStore(api_key=read_secret(real_settings.secrets_dir, "qdrant_api_key"),
                          collection=f"pel_test_{secrets.token_hex(4)}")  # fmt: skip
    gateway = build_real_gateway(real_settings, adapters={"ollama": adapter}, vectors=vectors)
    yield from serve(gateway, real_settings)


TOPIC = {"topic": "hotel limit"}


@pytest.fixture(autouse=True)
def own_topic() -> None:
    """Each test gets its own topic, so its own plan digest: approvals from other tests (they
    stay in the shared database) can never be the ones a test uses."""
    import secrets

    TOPIC["topic"] = f"hotel limit {secrets.token_hex(3)}"


def run(
    live: LiveReal, token: str, department: str = "engineering", wait: int = 20
) -> dict[str, Any]:
    inputs = {"department": department, "topic": TOPIC["topic"]}
    return dict(live.call(token, "run_workflow", {
        "workflow": WORKFLOW, "inputs": inputs, "wait_seconds": wait})["structuredContent"])  # fmt: skip


def finish(live: LiveReal, token: str, body: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while body.get("state") not in {"succeeded", "failed", "canceled"}:
        assert time.monotonic() < deadline, body
        time.sleep(0.2)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    return body


def test_prepare_approve_commit_and_single_use(
    live: LiveReal, tokens: Tokens, ollama: HeldEmbeddings, migrator: Engine, app_engine: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    index(live, token, TRAVEL)
    ollama.answer = "Hotels are capped at 180 euros a night."
    first = run(live, token)
    assert first["code"] == "APPROVAL_REQUIRED"
    approval = first["review_id"]
    assert approval
    assert approval.startswith("apr-")
    assert run(live, token)["review_id"] == approval  # the pending request is reused
    assert decide_approval(migrator, approval, "approved", "ops.alice")
    body = finish(live, token, run(live, token))
    assert body["state"] == "succeeded", body
    with app_engine.connect() as db:
        used = db.execute(text("SELECT used_job_id FROM pel.approvals WHERE id = :a"),
                          {"a": approval}).scalar_one()  # fmt: skip
    assert used == body["job_id"]
    again = run(live, token)
    assert again["code"] == "APPROVAL_REQUIRED"
    assert again["review_id"] != approval  # single use


def test_an_approval_covers_only_its_exact_plan(
    live: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    approval = run(live, token, "engineering")["review_id"]
    assert decide_approval(migrator, approval, "approved", "ops.alice")
    other = run(live, token, "sales")
    assert other["code"] == "APPROVAL_REQUIRED"
    assert other["review_id"] != approval


def test_another_person_cannot_use_my_approval(
    live: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    from pel_core.approvals import plan_digest
    from tests.services.test_p3_artifacts import who

    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    approval = run(live, token)["review_id"]
    assert decide_approval(migrator, approval, "approved", "ops.alice")
    template = live.gateway.workflows[WORKFLOW]
    store = ApprovalStore(app_engine, lambda: datetime.now(UTC))
    inputs = {"department": "engineering", "topic": TOPIC["topic"]}
    someone = who("user-employee-a")
    digest = plan_digest(WORKFLOW, template.digest, inputs, someone)
    assert store.state(someone, digest).usable is None
    mine = plan_digest(WORKFLOW, template.digest, inputs, who())
    assert not store.consume(approval, someone, mine, "job-" + "0" * 32)


def test_a_denied_plan_is_refused(live: LiveReal, tokens: Tokens, migrator: Engine) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    approval = run(live, token, "finance")["review_id"]
    assert decide_approval(migrator, approval, "denied", "ops.alice")
    assert run(live, token, "finance")["code"] == "POLICY_DENIED"
    assert not decide_approval(migrator, approval, "approved", "ops.alice")  # decided once


def test_the_gateway_role_cannot_decide(app_engine: Engine, live: LiveReal, tokens: Tokens,
                                        migrator: Engine) -> None:  # fmt: skip
    new_grant(migrator, "user-analyst-a")
    approval = run(live, tokens.password("pel-test-runner", "analyst-a"), "legal")["review_id"]
    for statement in (
        "UPDATE pel.approvals SET decision = 'approved', decided_by = 'x', decided_at = now() "
        "WHERE id = :a",
        "INSERT INTO pel.approvals (id, tenant_id, user_id, plan_digest, scope, requested_at, "
        "expires_at, decision, decided_by, decided_at) VALUES ('apr-' || repeat('1', 32), "
        "'tenant-synth-a', 'user-analyst-a', repeat('a', 64), '{}', now(), now() + interval '1h', "
        "'approved', 'x', now())",
    ):
        with pytest.raises(Exception, match="permission denied"), app_engine.begin() as db:
            db.execute(text(statement), {"a": approval})


def test_an_approval_that_expires_mid_run_stops_the_gated_step(
    live: LiveReal, tokens: Tokens, ollama: HeldEmbeddings, migrator: Engine, app_engine: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    index(live, token, TRAVEL)
    approval = run(live, token)["review_id"]
    assert decide_approval(migrator, approval, "approved", "ops.alice")
    ollama.embed_hold.clear()
    body = run(live, token, wait=0)
    assert ollama.embedding.wait(timeout=20)  # the search step is running; the brief is next
    with migrator.begin() as db:
        db.execute(
            text(
                "UPDATE pel.approvals SET requested_at = now() - interval '2 hours', "
                "expires_at = now() - interval '1 hour' WHERE id = :a"
            ),
            {"a": approval},
        )  # fmt: skip
    ollama.embed_hold.set()
    body = finish(live, token, body)
    assert body["state"] == "failed"
    with app_engine.connect() as db:
        code = db.execute(text("SELECT error_code FROM pel.jobs WHERE id = :j"),
                          {"j": body["job_id"]}).scalar_one()  # fmt: skip
    assert code == "approval_invalid"


def test_an_approval_can_be_consumed_only_once(
    live: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    """Defence in depth: even a caller that skipped the state lookup cannot consume twice."""
    from pel_core.approvals import plan_digest
    from tests.services.test_p3_artifacts import who

    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    approval = run(live, token)["review_id"]
    assert decide_approval(migrator, approval, "approved", "ops.alice")
    template = live.gateway.workflows[WORKFLOW]
    inputs = {"department": "engineering", "topic": TOPIC["topic"]}
    digest = plan_digest(WORKFLOW, template.digest, inputs, who())
    store = ApprovalStore(app_engine, lambda: datetime.now(UTC))
    with migrator.begin() as db:
        jobs = [
            db.execute(text(
                "INSERT INTO pel.jobs (id, tenant_id, user_id, client_id, capability, side_effect, "
                "request_digest, request, idempotency_key, state, attempts, max_attempts, "
                "not_before, deadline, created_at, updated_at) VALUES ("
                "'job-' || md5(random()::text), 'tenant-synth-a', 'user-analyst-a', "
                "'pel-test-runner', 'run_workflow', 'none', repeat('0', 64), '{}', "
                "'k-' || md5(random()::text), 'canceled', 0, 1, now(), now(), now(), now()) "
                "RETURNING id")).scalar_one()
            for _ in range(2)
        ]  # fmt: skip
    assert store.consume(approval, who(), digest, jobs[0])
    assert not store.consume(approval, who(), digest, jobs[1])
