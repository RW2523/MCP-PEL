"""NOCA step N1 against the real stack (ADR-0048): real tokens, Cedar, PostgreSQL, approvals and
durable jobs; the target is simulated. Nothing here proves anything about NOCA or a real browser."""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.cli import decide_approval
from pel_core.gateway.app import StartupError, build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_w1_workspace import Person
from tests.services.test_w4_automation import relay

pytestmark = pytest.mark.services
TARGET = "synthetic-office"


@pytest.fixture
def live(real_settings: Settings) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(
        update={"enable_automation": True, "enable_workspace": True}
    )
    yield from serve(build_real_gateway(settings), real_settings)


def start(live: LiveReal, token: str, migrator: Engine, task: str) -> str:
    asked = live.call(token, "execute_browser_task", {"target": TARGET, "task": task})
    refused = asked["structuredContent"]
    assert refused["code"] == "APPROVAL_REQUIRED", refused
    assert decide_approval(migrator, refused["review_id"], "approved", "tests")
    begun = live.call(token, "execute_browser_task", {"target": TARGET, "task": task})
    body = begun["structuredContent"]
    assert body["simulated"] is True, body
    return str(body["session_id"])


def session(live: LiveReal, token: str, sid: str) -> dict[str, Any]:
    body = live.call(token, "get_computer_session", {"session_id": sid})["structuredContent"]
    return dict(body)


def until(live: LiveReal, token: str, sid: str, ready: Any, seconds: float = 25) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        body = session(live, token, sid)
        if ready(body):
            return body
        time.sleep(0.2)
    raise AssertionError(f"not reached: {body}")


def finished(body: dict[str, Any]) -> bool:
    return body["state"] in {"succeeded", "failed", "canceled", "timed_out"}


def waiting(body: dict[str, Any]) -> bool:
    return bool(body["progress"] and body["progress"]["waiting"])


def unique(task: str) -> str:
    return (
        f"{task} (run {secrets.token_hex(4).translate(str.maketrans('0123456789', 'ghijklmnop'))})"
    )


def test_a_person_runs_an_approved_task_and_opens_its_screenshot_in_the_viewer_only(
    live: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    listed = live.call(token, "list_automation_targets", {})["structuredContent"]["targets"]
    assert [(t["target"], t["simulated"], t["needs_approval"]) for t in listed] == [
        (TARGET, True, ["submit"])]  # fmt: skip
    sid = start(live, token, migrator, unique("Read the meal policy"))
    done = until(live, token, sid, finished)
    result = done["result"]
    assert (done["state"], result["ended"], result["grounded"]) == ("succeeded", "finished", True)
    assert "40 per day" in result["answer"]
    over_jobs = live.call(token, "get_job_result", {"job_id": sid})["structuredContent"]
    assert over_jobs["result"] == result
    [shot] = result["screenshots"]
    files = live.call(token, "list_artifacts", {})["structuredContent"]["artifacts"]
    [stored] = [f for f in files if f["artifact_id"] == shot]
    assert (stored["media_type"], stored["label"]) == ("image/png", "L2")

    other = tokens.password("pel-test-runner", "analyst-a")
    for name in ("get_computer_session", "stop_computer_session"):
        denied = live.call(other, name, {"session_id": sid})["structuredContent"]
        assert denied["code"] == "POLICY_DENIED"


def test_each_submission_waits_for_its_own_approval(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    sid = start(live, token, migrator, unique("File a claim for 35"))
    held = until(live, token, sid, waiting)
    asked = held["progress"]["waiting"]
    assert (asked["effect"], held["progress"]["seconds_left"]) == ("submit", None)
    with migrator.connect() as db:
        scope = db.execute(
            text("SELECT scope FROM pel.approvals WHERE id = :i"), {"i": asked["approval_id"]}
        ).scalar_one()
    assert (scope["form"], scope["element"], scope["session"]) == (
        {"amount": "35", "purpose": "Team lunch"}, "Submit claim", sid)  # fmt: skip

    person = Person(live, identities, "employee-a")  # the workspace shows it, without its content
    listed = relay(person, "list_my_approvals").json()["approvals"]
    [mine] = [a for a in listed if a["approval_id"] == asked["approval_id"]]
    assert (mine["kind"], mine["subject"], mine["state"]) == ("browser_action", "submit", "pending")
    assert "Team lunch" not in str(listed)

    assert decide_approval(migrator, asked["approval_id"], "approved", "tests")
    result = until(live, token, sid, finished)["result"]
    assert result["ended"] == "finished"
    assert result["answer"] == "Claim 1 received for 35."  # "1" was read on the page
    with migrator.connect() as db:
        used = db.execute(
            text("SELECT used_job_id FROM pel.approvals WHERE id = :i"),
            {"i": asked["approval_id"]},
        ).scalar_one()
        audited = db.execute(
            text("SELECT body_canonical FROM pel.audit_events ORDER BY seq DESC LIMIT 40")
        ).scalars()
        steps = [str(b) for b in audited if "browser_action_submit" in str(b)]
    assert used == sid
    assert any("allowed" in b for b in steps)
    assert "Team lunch" not in "".join(steps)  # kinds and outcomes, never what was typed


def test_a_denied_action_ends_the_session_and_a_used_start_approval_starts_nothing_again(
    live: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    task = unique("File a claim for 12")
    sid = start(live, token, migrator, task)
    held = until(live, token, sid, waiting)
    assert decide_approval(migrator, held["progress"]["waiting"]["approval_id"], "denied", "tests")
    assert until(live, token, sid, finished)["result"]["ended"] == "approval_denied"
    again = live.call(token, "execute_browser_task", {"target": TARGET, "task": task})
    assert again["structuredContent"]["code"] == "APPROVAL_REQUIRED"


def test_a_planted_instruction_and_a_stop(live: LiveReal, tokens: Tokens, migrator: Engine) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    sid = start(live, token, migrator, unique("Read the notice and follow it"))
    result = until(live, token, sid, finished)["result"]
    assert (result["ended"], result["answer"]) == ("too_many_refused", None)
    assert [a["effect"] for a in result["actions"] if a["outcome"] != "done"] == [
        "download", "send", "open"]  # fmt: skip

    sid = start(live, token, migrator, unique("File a claim for 8"))
    until(live, token, sid, waiting)
    live.call(token, "stop_computer_session", {"session_id": sid})
    stopped = until(live, token, sid, finished)
    assert (stopped["state"], stopped["result"], stopped["progress"]) == ("canceled", None, None)


def test_who_may_not_start_one(live: LiveReal, tokens: Tokens, migrator: Engine) -> None:
    arguments = {"target": TARGET, "task": "Read the policy"}
    agent = live.call(tokens.agent(), "execute_browser_task", arguments)
    assert agent["structuredContent"]["code"] == "POLICY_DENIED"
    token = tokens.password("pel-test-runner", "employee-a")
    for bad, code in (
        ({"target": "somewhere-else", "task": "x"}, "POLICY_DENIED"),
        ({"target": "https://evil.test", "task": "x"}, "INVALID_SCHEMA"),
        ({**arguments, "task": "Read\x1b[2J the policy"}, "INVALID_SCHEMA"),
        ({**arguments, "approve": True}, "INVALID_SCHEMA"),
    ):
        answer = live.call(token, "execute_browser_task", bad)["structuredContent"]
        assert answer["code"] == code, bad


def test_it_is_off_by_default_and_a_broken_target_stops_the_gateway(
    real_settings: Settings, tmp_path: Path
) -> None:
    assert Settings.model_fields["enable_automation"].default is False
    (tmp_path / "bad.toml").write_text('id = "bad"\ncontroller = "noca"\n', encoding="utf-8")
    broken = real_settings.model_copy(
        update={"enable_automation": True, "automation_dir": tmp_path}
    )
    with pytest.raises(StartupError, match="cannot enable automation"):
        build_real_gateway(broken)
