"""W3 workspace tool relay against the real stack (ADR-0037): the Knowledge screen calls an
allowlisted set of tools by name; each goes through ``GatewayService.call`` under the person's own
context, so it answers exactly what the same person's MCP host would, and nothing else is
reachable. Writes need CSRF and the Origin; someone else's job looks like none."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from typing import Any

import pytest

from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from pel_core.workspace.app import WORKSPACE_TOOLS
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_w1_workspace import Person

pytestmark = pytest.mark.services


@pytest.fixture
def live(real_settings: Settings) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"enable_workspace": True})
    yield from serve(build_real_gateway(settings), real_settings)


def relay(person: Person, name: str, arguments: dict[str, Any] | None = None, **kw: Any) -> Any:
    return person.request("POST", f"/api/v1/tools/{name}", arguments or {}, **kw)


def test_only_allowlisted_tools_are_reachable_even_when_permitted(
    live: LiveReal, identities: dict[str, Any], migrator: Any
) -> None:
    new_grant(migrator, "user-analyst-a")
    person = Person(live, identities, "analyst-a")
    assert "compute_privately" not in WORKSPACE_TOOLS
    arguments = {"operation": "calculate_average", "resource": "finance_db",
                 "parameters": {"field": "salary_usd", "department": "engineering"}}  # fmt: skip
    assert relay(person, "compute_privately", arguments).status_code == 404  # MCP only
    assert relay(person, "issue_grant").status_code == 404
    assert relay(person, "../session").status_code in {404, 405}


def test_a_relayed_call_answers_what_the_mcp_host_gets(
    live: LiveReal, identities: dict[str, Any], tokens: Tokens
) -> None:
    person = Person(live, identities, "employee-a")
    stored = relay(person, "store_artifact", {
        "media_type": "text/plain", "label": "L2",
        "content_base64": base64.b64encode(b"Synthetic workspace note W3.").decode()})  # fmt: skip
    assert stored.status_code == 200, stored.text
    artifact = stored.json()["artifact_id"]
    listed = relay(person, "list_artifacts").json()["artifacts"]
    assert artifact in {a["artifact_id"] for a in listed}
    token = tokens.password("pel-test-runner", "employee-a")
    over_mcp = live.call(token, "list_artifacts", {})["structuredContent"]["artifacts"]
    assert {a["artifact_id"] for a in over_mcp} == {a["artifact_id"] for a in listed}
    # the content never comes back through the relay: the managed viewer shows it
    assert "Synthetic workspace note" not in str(listed)
    assert relay(person, "delete_artifact", {"artifact_id": artifact}).status_code == 200


def test_relayed_writes_need_csrf_and_the_origin_and_refusals_keep_their_code(
    live: LiveReal, identities: dict[str, Any]
) -> None:
    person = Person(live, identities, "employee-a")
    body = {"media_type": "text/plain",
            "content_base64": base64.b64encode(b"Synthetic forged upload.").decode()}  # fmt: skip
    assert relay(person, "store_artifact", body, csrf=False).status_code == 403
    assert relay(person, "store_artifact", body, origin="https://evil.example").status_code == 403
    bad = relay(person, "store_artifact", {"media_type": "text/html", "content_base64": "AAAA"})
    assert bad.status_code == 422
    assert bad.json() == {"error": "invalid_schema"}
    hr = Person(live, identities, "hr-admin-a")
    refused = relay(hr, "generate_image", {"prompt": "Synthetic"})  # not a tool for this role
    assert refused.status_code in {403, 503}


def test_someone_elses_job_looks_like_none(live: LiveReal, identities: dict[str, Any]) -> None:
    other = Person(live, identities, "analyst-a")
    fake_job = "job-" + "0" * 32
    for name in ("get_job_status", "get_job_result", "cancel_job"):
        assert relay(other, name, {"job_id": fake_job}).status_code == 403, name
