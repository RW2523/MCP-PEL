"""W4 automation against the real stack (ADR-0039): the job history and approval tools answer
about the caller only, without requests, results, inputs or texts; the workspace relays the
automation tools and, when a reviewed workflow needs approval, returns the person's own approval
id so the approval centre can follow it. Ollama is the scripted fake of the workflow tests."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.vector import QdrantStore
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_p5_documents import LOCK
from tests.services.test_p6_workflows import Ollama, run
from tests.services.test_w1_workspace import Person

pytestmark = pytest.mark.services


@pytest.fixture
def live(real_settings: Settings, scratch_collection: str) -> Iterator[LiveReal]:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(Ollama()), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    vectors = QdrantStore(
        api_key=read_secret(real_settings.secrets_dir, "qdrant_api_key"),
        collection=scratch_collection,
    )
    settings = real_settings.model_copy(update={"enable_workspace": True})
    gateway = build_real_gateway(settings, adapters={"ollama": adapter}, vectors=vectors)
    yield from serve(gateway, real_settings)


def relay(person: Person, name: str, arguments: dict[str, Any] | None = None) -> httpx2.Response:
    return person.request("POST", f"/api/v1/tools/{name}", arguments or {})


def test_job_history_lists_the_callers_own_jobs_without_their_content(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    done = run(live, token, "engineering", "Synthetic topic W4-HISTORY")
    assert done["state"] == "succeeded", done
    person = Person(live, identities, "analyst-a")
    assert "automation" in person.get("/api/v1/session").json()["sections"]
    jobs = relay(person, "list_my_jobs").json()["jobs"]
    mine = [j for j in jobs if j["job_id"] == done["job_id"]]
    assert mine == [{**mine[0], "tool": "run_workflow", "state": "succeeded"}]
    assert "W4-HISTORY" not in str(jobs)  # never the request
    assert relay(person, "list_my_jobs", {"state": "active"}).json()["jobs"] == [
        j for j in jobs if j["state"] in {"queued", "running", "retry_wait", "cancel_requested"}
    ]
    over_mcp = live.call(token, "list_my_jobs", {})["structuredContent"]["jobs"]
    assert done["job_id"] in {j["job_id"] for j in over_mcp}
    stranger = Person(live, identities, "employee-a")
    assert done["job_id"] not in str(relay(stranger, "list_my_jobs").json())


def test_a_reviewed_workflow_waits_for_approval_and_the_person_can_follow_it(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    person = Person(live, identities, "analyst-a")
    # A fresh topic each run: an identical pending request is reused, and after many runs an old
    # one falls outside the newest 50 that list_my_approvals returns.
    topic = f"Synthetic topic W4-APPROVAL {secrets.token_hex(4)}"
    asked = relay(person, "run_workflow", {
        "workflow": "department_brief_reviewed_v1",
        "inputs": {"department": "sales", "topic": topic}})  # fmt: skip
    assert asked.status_code == 403
    body = asked.json()
    assert body["error"] == "approval_required"
    review = body["review_id"]
    listed = relay(person, "list_my_approvals").json()["approvals"]
    mine = [a for a in listed if a["approval_id"] == review]
    assert len(mine) == 1
    assert (mine[0]["kind"], mine[0]["subject"], mine[0]["state"]) == (
        "workflow", "department_brief_reviewed_v1", "pending")  # fmt: skip
    assert "W4-APPROVAL" not in str(listed)  # never the inputs
    preview = relay(person, "validate_workflow", {
        "workflow": "department_brief_reviewed_v1",
        "inputs": {"department": "sales", "topic": "x"}}).json()  # fmt: skip
    assert preview["approval"] != "not_needed"
    stranger = Person(live, identities, "employee-a")
    assert review not in str(relay(stranger, "list_my_approvals").json())
