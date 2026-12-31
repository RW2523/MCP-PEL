"""E5b over HTTP (ADR-0027): real tokens, Cedar, approvals (single and standing), jobs and the
workflow engine; the internet is a stand-in (feeds, a calendar and Telegram), and Ollama is a fake.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.cli import decide_approval
from pel_core.egress.destinations import Destination
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p5_vision import LOCK
from tests.unit.test_e5b_egress import ICS, RSS

pytestmark = pytest.mark.services
OWNER = "user-analyst-a"


class Internet:
    """Answers for the reviewed destinations; records what reached Telegram."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.requests: list[str] = []

    def resolve(self, host: str) -> list[str]:
        return ["10.1.2.3"] if host == "feeds.arstechnica.com" else ["93.184.216.34"]

    def fetch(self, destination: Destination, address: str, method: str, target: str,
              body: bytes | None, headers: Mapping[str, str], limit: int) -> Any:  # fmt: skip
        self.requests.append(destination.id)
        if destination.kind == "telegram":
            self.sent.append(json.loads(body or b"{}"))
            reply = {"ok": True, "result": {"message_id": len(self.sent)}}
            return 200, {"content-type": "application/json"}, json.dumps(reply).encode()
        if destination.kind == "calendar":
            return 200, {"content-type": "text/calendar"}, ICS.encode()
        return 200, {"content-type": "application/rss+xml"}, RSS


class FakeOllama:
    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/version":
            return httpx2.Response(200, json={"version": "0.40.25"})
        if request.url.path == "/api/tags":
            models = [{"name": n, "digest": e["manifest_sha256"]} for n, e in LOCK.items()]
            return httpx2.Response(200, json={"models": models})
        lines = [{"message": {"content": "- GB10 news: a short summary."}, "done": False},
                 {"message": {"content": ""}, "done": True, "eval_count": 5}]  # fmt: skip
        return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


@pytest.fixture
def internet() -> Internet:
    return Internet()


def owner_files(tmp_path: Path) -> tuple[Path, Path]:
    egress = tmp_path / "egress.toml"
    egress.write_text(f'[telegram]\nchat_id = 4242\nuser_id = "{OWNER}"\n'
                      '[calendar]\nics_url = "https://calendar.example.com/ical/secret/basic.ics"\n'
                      f'user_id = "{OWNER}"\n')  # fmt: skip
    egress.chmod(0o600)
    token = tmp_path / "telegram_bot_token"
    token.write_text("123456789:" + "B" * 35)
    token.chmod(0o600)
    return egress, token


@pytest.fixture
def live(real_settings: Settings, internet: Internet, tmp_path: Path) -> Iterator[LiveReal]:
    egress, token = owner_files(tmp_path)
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(FakeOllama()), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    settings = real_settings.model_copy(update={
        "enable_egress": True, "owner_egress": egress, "telegram_token_file": token})  # fmt: skip
    gateway = build_real_gateway(settings, adapters={"ollama": adapter},
                                 egress_network=(internet.resolve, internet.fetch))  # fmt: skip
    yield from serve(gateway, real_settings)


def finish(live: LiveReal, token: str, body: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while body.get("state") not in {"succeeded", "failed", "canceled"}:
        assert "code" not in body, body
        assert time.monotonic() < deadline, body
        time.sleep(0.1)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    if body["state"] == "succeeded" and "result" not in body:
        body = live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return body


def test_news_comes_only_from_approved_feeds_at_public_addresses(
    live: LiveReal, tokens: Tokens, internet: Internet
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    out = live.call(token, "read_news_feeds", {"max_items": 10})["structuredContent"]["result"]
    status = {s["id"]: s["status"] for s in out["sources"]}
    assert status["ars_technica"] == "address_refused"  # it resolved to a private address
    assert status["hacker_news"] == "ok"
    assert out["items"][0]["title"] == "GB10 news"
    assert out["label"] == "L0"
    assert "ars_technica" not in internet.requests  # never contacted


def test_egress_is_off_unless_switched_on(live_real: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    listing = live_real.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token).json()
    names = {t["name"] for t in listing["result"]["tools"]}
    assert not names & {"read_news_feeds", "send_agent_notification", "propose_meeting_times"}


def test_a_message_needs_approval_of_its_exact_text_and_goes_to_the_owner_only(
    live: LiveReal, tokens: Tokens, internet: Internet, migrator: Engine, app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    message = "Reminder: review the GB10 benchmark notes."
    first = live.call(token, "send_agent_notification", {"text": message})["structuredContent"]
    assert first["code"] == "APPROVAL_REQUIRED"
    with app_engine.connect() as db:
        scope = db.execute(text("SELECT scope FROM pel.approvals WHERE id = :a"),
                           {"a": first["review_id"]}).scalar_one()  # fmt: skip
    assert scope["text"] == message  # the approver reads exactly what would be sent
    assert internet.sent == []
    assert decide_approval(migrator, first["review_id"], "approved", "owner.test")
    sent = finish(live, token, live.call(token, "send_agent_notification",
                                         {"text": message})["structuredContent"])  # fmt: skip
    assert sent["state"] == "succeeded", sent
    assert internet.sent == [{"chat_id": 4242, "text": message, "disable_web_page_preview": True}]
    other = live.call(token, "send_agent_notification", {"text": message + " (edited)"})
    assert other["structuredContent"]["code"] == "APPROVAL_REQUIRED"  # a new text, a new approval
    employee = tokens.password("pel-test-runner", "employee-a")
    refused = live.call(employee, "send_agent_notification", {"text": message})
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"  # not their chat
    assert len(internet.sent) == 1


def run(live: LiveReal, token: str, workflow: str, inputs: dict[str, str]) -> dict[str, Any]:
    return dict(live.call(token, "run_workflow", {"workflow": workflow, "inputs": inputs,
                                                  "wait_seconds": 20})["structuredContent"])  # fmt: skip


def test_a_standing_approval_covers_repeated_digests_to_the_owner(
    live: LiveReal, tokens: Tokens, internet: Internet, migrator: Engine, app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    inputs = {"focus": f"AI hardware {time.monotonic_ns()}"}
    first = run(live, token, "news_digest_v1", inputs)
    assert first["code"] == "APPROVAL_REQUIRED"
    approval = first["review_id"]
    with app_engine.connect() as db:
        row = db.execute(text("SELECT scope, max_uses FROM pel.approvals WHERE id = :a"),
                         {"a": approval}).one()  # fmt: skip
    assert row.scope["standing"] == {"days": 30, "runs": 60}
    assert row.max_uses == 60
    assert decide_approval(migrator, approval, "approved", "owner.test")
    for _ in range(2):  # one decision, two runs (as a schedule would)
        body = finish(live, token, run(live, token, "news_digest_v1", inputs))
        assert body["state"] == "succeeded", body
        assert body["result"]["outputs"]["digest"] == "- GB10 news: a short summary."
    assert [m["text"] for m in internet.sent] == [
        "MCP-PEL news digest\n- GB10 news: a short summary."
    ] * 2
    with app_engine.connect() as db:
        uses = db.execute(text("SELECT uses FROM pel.approvals WHERE id = :a"),
                          {"a": approval}).scalar_one()  # fmt: skip
    assert uses == 2


def test_meeting_proposals_stay_private_and_only_a_fixed_note_is_sent(
    live: LiveReal, tokens: Tokens, internet: Internet, migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    direct = live.call(
        token, "propose_meeting_times", {"timezone": "Europe/Berlin", "days_ahead": 7}
    )
    assert direct.get("isError") is not True, direct
    assert direct["structuredContent"]["result"]["label"] == "L2"
    employee = tokens.password("pel-test-runner", "employee-a")
    refused = live.call(employee, "propose_meeting_times", {"timezone": "Europe/Berlin"})
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"  # not their calendar
    inputs = {"timezone": "Europe/Berlin"}
    first = run(live, token, "meeting_proposals_v1", inputs)
    if first.get("code") == "APPROVAL_REQUIRED":
        assert decide_approval(migrator, first["review_id"], "approved", "owner.test")
        first = run(live, token, "meeting_proposals_v1", inputs)
    # Otherwise an earlier run's standing approval (30 days) still covers this exact plan.
    body = finish(live, token, first)
    assert body["state"] == "succeeded", body
    # Workflow outputs are text. The slots are in the coming days, whatever year that is.
    starts = re.findall(r"'start': '([^']+)'", body["result"]["outputs"]["slots"])
    now = datetime.now(UTC)
    assert starts
    assert all(now < datetime.fromisoformat(at) < now + timedelta(days=15) for at in starts)
    (note,) = internet.sent
    assert note["text"] == "MCP-PEL: your meeting proposals are ready. Ask MCP-PEL for them."
    assert "Alice" not in json.dumps(internet.sent)


def test_revoking_the_grant_stops_a_notification_still_waiting_to_be_sent(
    live: LiveReal, tokens: Tokens, internet: Internet, migrator: Engine, app_engine: Engine
) -> None:
    """Final stabilization: an approved message whose job has not run yet is never sent once the
    grant it was asked under ends (revocation applies to pending outbound effects too)."""
    from pel_core.cli import revoke_grant
    from tests.services.conftest import new_grant

    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    message = f"Pending message {time.monotonic_ns()}"
    first = live.call(token, "send_agent_notification", {"text": message})["structuredContent"]
    assert decide_approval(migrator, first["review_id"], "approved", "owner.test")
    control = live.gateway.worker_control
    assert control is not None
    assert control.scale("cpu", 0) == "scaled"  # hold the job in the queue
    try:
        queued = live.call(token, "send_agent_notification", {"text": message})["structuredContent"]
        assert queued["state"] == "queued", queued
        assert revoke_grant(migrator, grant)
    finally:
        assert control.scale("cpu", 2) == "scaled"
    deadline = time.monotonic() + 30
    state = queued["state"]
    while state not in {"succeeded", "failed", "canceled"} and time.monotonic() < deadline:
        time.sleep(0.2)
        with app_engine.connect() as db:
            row = db.execute(text("SELECT state, error_code FROM pel.jobs WHERE id = :j"),
                             {"j": queued["job_id"]}).one()  # fmt: skip
        state = row.state
    assert (state, row.error_code) == ("failed", "not_authorized")
    assert internet.sent == []
