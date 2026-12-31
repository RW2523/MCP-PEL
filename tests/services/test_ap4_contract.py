"""AP4 (ADR-0045): real answers of the running API match the published OpenAPI document, and what a
route does not take (an idempotency key, a query parameter) is refused rather than ignored.
Real Keycloak tokens, PostgreSQL; scripted models only."""

from __future__ import annotations

import base64
import json
import secrets
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from jsonschema import Draft202012Validator
from sqlalchemy import Engine

from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens
from tests.services.test_ap2_api import EVERY_SCOPE, App
from tests.services.test_ap2_api import live as ap2_live
from tests.services.test_ap2_api import scopes as ap2_scopes
from tests.services.test_ap3_api import settle

pytestmark = pytest.mark.services
DOCUMENT: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[2] / "docs/openapi/application-api-v1.json").read_text()
)


@pytest.fixture
def live(real_settings: Settings, tmp_path: Path) -> Iterator[LiveReal]:
    yield from ap2_live.__wrapped__(real_settings, tmp_path)  # type: ignore[attr-defined]


@pytest.fixture
def scopes(migrator: Engine) -> Iterator[Any]:
    yield from ap2_scopes.__wrapped__(migrator)  # type: ignore[attr-defined]


def check(response: httpx2.Response, method: str, path: str) -> Any:
    """The answer, after validating it against the documented schema for its status."""
    documented = DOCUMENT["paths"][path][method.lower()]["responses"]
    status = str(response.status_code)
    assert status in documented, (method, path, status, response.text)
    schema = {**documented[status]["content"]["application/json"]["schema"],
              "components": DOCUMENT["components"]}  # fmt: skip
    problems = [e.message for e in Draft202012Validator(schema).iter_errors(response.json())]
    assert not problems, (method, path, status, problems[:3])
    assert response.headers["pel-api-version"] == "1", path
    return response.json()


def test_real_answers_match_the_published_document(
    live: LiveReal, tokens: Tokens, scopes: Any
) -> None:
    scopes(*EVERY_SCOPE, "conversations:read", "conversations:write")
    app = App(live, tokens, "employee-a")
    covered = set()

    def call(method: str, path: str, body: Any = None, *, at: str | None = None,
             headers: dict[str, str] | None = None) -> Any:  # fmt: skip
        documented = "/" + path.split("?")[0]
        covered.add((method, at or documented))
        return check(app.request(method, "/" + path, body, headers=headers), method,
                     at or documented)  # fmt: skip

    for path in ("capabilities", "models", "inference-backends", "artifacts", "documents",
                 "jobs", "jobs?state=succeeded", "video-workflows", "approvals",
                 "access-requests", "events", "notifications", "devices", "conversations",
                 "projects", "private-apis", "collections"):  # fmt: skip
        call("GET", path)

    stored = call("POST", "artifacts", {
        "media_type": "text/plain", "content_base64": base64.b64encode(b"Synthetic").decode()})  # fmt: skip
    call("DELETE", f"artifacts/{stored['artifact_id']}", at="/artifacts/{artifact_id}")
    call("DELETE", f"artifacts/{stored['artifact_id']}", at="/artifacts/{artifact_id}")  # gone

    task = {"duration_ms": 30000, "value": secrets.randbelow(10**6)}
    job = call("POST", "tools/submit_mock_task", task, at="/tools/{name}")["job_id"]
    call("GET", f"jobs/{job}", at="/jobs/{job_id}")
    call("POST", f"jobs/{job}/cancel", at="/jobs/{job_id}/cancel")
    call("GET", f"jobs/{job}/result", at="/jobs/{job_id}/result")

    for path in (
        "graphs",
        "graphs/query",
        "graphs/answer",
        "graphs/export",
        "video-analyses",
        "video-parts",
        "private-api-calls",
        "transcriptions",
        "speech",
        "video-jobs",
        "access-requests",
        "collections",
        "summaries",
        "comparisons",
    ):
        call("POST", path, {"unexpected": 1})
    call("POST", "graphs/query", {"depth": 1})
    made = call("POST", "collections", {"name": f"Synthetic {secrets.token_hex(4)}"})
    group = made["collection_id"]
    call("PATCH", f"collections/{group}", {"name": "Synthetic, renamed"},
         at="/collections/{collection_id}")  # fmt: skip
    call("DELETE", f"collections/{group}", at="/collections/{collection_id}")
    call("DELETE", f"graphs/doc-{secrets.token_hex(16)}", at="/graphs/{document_id}")

    project = call("POST", "projects", {"name": "Synthetic"})["id"]
    call("PATCH", f"projects/{project}", {"name": "Synthetic 2"}, at="/projects/{project_id}")
    chat = call("POST", "conversations", {"title": "Synthetic", "project_id": project})["id"]
    one = "/conversations/{conversation_id}"
    call("PATCH", f"conversations/{chat}", {"title": "Renamed"}, at=one)
    key = {"Idempotency-Key": f"ap4-{secrets.token_hex(8)}"}
    said = {"body": "Synthetic: hello", "mode": "text"}
    sent = call("POST", f"conversations/{chat}/messages", said, at=f"{one}/messages", headers=key)
    again = call("POST", f"conversations/{chat}/messages", said, at=f"{one}/messages", headers=key)
    assert again["answer"]["id"] == sent["answer"]["id"]  # the same send, one job
    answer = sent["answer"]["id"]
    settle(app, answer)
    assert call("GET", f"answers/{answer}", at="/answers/{message_id}")["state"] == "succeeded"
    retried = call("POST", f"messages/{answer}/retry", {}, at="/messages/{message_id}/retry")
    settle(app, retried["answer"]["id"])
    call("POST", f"answers/{answer}/cancel", at="/answers/{message_id}/cancel")
    assert len(call("GET", f"conversations/{chat}", at=one)["messages"]) == 3
    call("DELETE", f"conversations/{chat}", at=one)
    call("GET", f"conversations/{chat}", at=one)  # 404, documented
    call("DELETE", f"projects/{project}", at="/projects/{project_id}")

    documented = {(m.upper(), path) for path, ops in DOCUMENT["paths"].items() for m in ops}
    assert covered == documented  # every operation answered at least once


def test_what_a_route_does_not_take_is_refused(live: LiveReal, tokens: Tokens, scopes: Any) -> None:
    scopes("conversations:read", "conversations:write", "local_inference:write", "jobs:read",
           "self_service:read")  # fmt: skip
    app = App(live, tokens, "employee-a")
    key = {"Idempotency-Key": f"ap4-{secrets.token_hex(8)}"}
    other = f"ap4-{secrets.token_hex(8)}"
    for method, path, body in (("POST", "/conversations", {"title": "x"}), ("GET", "/events", None),
                               ("POST", "/projects", {"name": "x"})):  # fmt: skip
        answer = app.request(method, path, body, headers=key)
        assert (answer.status_code, answer.json()["error"]) == (422, "idempotency_not_supported")
    for path in ("/conversations?titel=x", "/projects?q=1", "/devices?all=1", "/capabilities?x=1"):
        assert app.get(path).status_code == 422, path
    chat = app.request("POST", "/conversations", {"title": "Synthetic"}).json()["id"]
    both = app.request("POST", f"/conversations/{chat}/messages",
                       {"body": "x", "mode": "text", "client_key": other}, headers=key)  # fmt: skip
    assert both.status_code == 422
    app.request("DELETE", f"/conversations/{chat}")
