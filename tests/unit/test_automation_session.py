"""ADR-0048: one session's loop with a hostile agent, a hostile page and a person who may say no.
No database: the approval store and the file store are small stand-ins; the real ones are in
tests/services/test_n1_automation.py."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest

from pel_core.approvals import ApprovalState
from pel_core.automation.contract import Action, Element, Observation
from pel_core.automation.session import AutomationSessions, BrowserTask
from pel_core.automation.synthetic import SyntheticOperator
from pel_core.automation.targets import AutomationTarget, load_targets
from pel_core.jobs.worker import Canceled, HandlerFailed

TARGET = load_targets()["synthetic-office"]
SITE = "https://expenses.synthetic.test"
PERSON = SimpleNamespace(tenant_id="t", user_id="u", agent_id=None)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Approvals:
    """Decides each request by ``decide`` once it is polled."""

    def __init__(self, decide: Callable[[dict[str, Any]], str | None]) -> None:
        self.decide = decide
        self.asked: list[dict[str, Any]] = []
        self.digests: list[str] = []
        self.consumed: list[str] = []
        self.start_ok = True

    def valid_for(self, *_: Any) -> bool:
        return False

    def consume(self, approval: str, ctx: Any, digest: str, job: str) -> bool:
        if approval == "start":
            return self.start_ok
        self.consumed.append(approval)
        return True

    def request(self, ctx: Any, digest: str, scope: dict[str, Any], *, ttl: timedelta) -> str:
        assert ttl > timedelta(0)
        self.asked.append(scope)
        self.digests.append(digest)
        return f"apr-{len(self.asked)}"

    def state(self, ctx: Any, digest: str) -> ApprovalState:
        said = self.decide(self.asked[-1])
        name = f"apr-{len(self.asked)}"
        return ApprovalState(name if said == "yes" else None, name, said == "no")


class Files:
    def __init__(self) -> None:
        self.stored: list[dict[str, Any]] = []

    def put(self, ctx: Any, data: bytes, **values: Any) -> Any:
        self.stored.append(values)
        return SimpleNamespace(id=f"art-{len(self.stored):032x}")


class Bench:
    def __init__(
        self, operator: Any = None,
        decide: Callable[[dict[str, Any]], str | None] = lambda _: "yes",
        target: AutomationTarget = TARGET,
    ) -> None:  # fmt: skip
        self.clock = Clock()
        self.operator = operator or SyntheticOperator()
        self.approvals, self.files = Approvals(decide), Files()
        self.sessions = AutomationSessions(self.clock)
        self.audit: list[tuple[str, str]] = []
        self.owner: Any = PERSON
        self.permitted = True
        self.canceled = False
        self.target = target
        self.job_task = "Read the policy"
        self.handler = BrowserTask(
            targets={target.id: target},
            owners=cast("Any", SimpleNamespace(resolve_job_owner=lambda **_: self.owner)),
            approvals=cast("Any", self.approvals), artifacts=cast("Any", self.files),
            permits=lambda ctx, name: self.permitted,
            record=lambda ctx, name, outcome: self.audit.append((name, outcome)),
            sessions=self.sessions, operator=lambda _: self.operator, sleep=self.clock.sleep,
        )  # fmt: skip

    def run(self, task: str = "Read the policy") -> dict[str, Any]:
        job = SimpleNamespace(
            id="job-1", user_id="u", tenant_id="t", agent_id=None, client_id="c", grant_id=None,
            deadline=datetime(2027, 1, 1, tzinfo=UTC),
            request={"target": self.target.id, "task": task, "approval_id": "start"},
        )  # fmt: skip
        result = self.handler(cast("Any", job), lambda: self.canceled, cast("Any", None))
        return dict(result)


class Scripted(SyntheticOperator):
    """The simulated site under an agent that proposes exactly ``script``."""

    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.reasons: list[str | None] = []
        self.resets = 0
        super().__init__()

    def reset(self) -> None:
        super().reset()
        self.resets += 1

    def propose(self, seen: Observation, refused: str | None) -> object:
        self.reasons.append(refused)
        return self.script.pop(0) if self.script else {"kind": "finish", "text": "done"}


CLAIM = (
    {"kind": "click", "element": "new-claim"},
    {"kind": "type", "element": "amount", "text": "35"},
    {"kind": "click", "element": "submit"},
)


def outcomes(result: dict[str, Any]) -> list[tuple[str, str]]:
    return [(a["effect"], a["outcome"]) for a in result["actions"]]


def test_reading_needs_no_further_approval_and_the_answer_is_grounded() -> None:
    bench = Bench()
    result = bench.run()
    assert (result["ended"], result["grounded"], result["simulated"]) == ("finished", True, True)
    assert "40 per day" in result["answer"]
    assert bench.approvals.asked == []
    assert outcomes(result) == [("navigate", "done"), ("read", "done"), ("screenshot", "done")]
    [stored] = bench.files.stored
    assert (stored["label"], stored["ttl"]) == ("L2", timedelta(hours=1))


def test_a_submission_waits_for_the_exact_form_and_happens_once() -> None:
    bench = Bench(operator := Scripted(*CLAIM))
    received: list[Any] = []
    perform = operator.perform

    def watched(action: Action, expected: str) -> Observation:
        after = perform(action, expected)
        received[:] = operator.claims
        return after

    operator.perform = watched  # type: ignore[method-assign]
    result = bench.run("File a claim for 35")
    assert result["ended"] == "finished"
    assert received == [{"amount": "35"}]
    [asked] = bench.approvals.asked
    assert (asked["effect"], asked["element"], asked["form"], asked["page"]) == (
        "submit", "Submit claim", {"amount": "35"}, f"{SITE}/claims/new")  # fmt: skip
    assert asked["simulated"] is True
    assert ("browser_action_submit", "allowed") in bench.audit


@pytest.mark.parametrize(
    ("decide", "ended"),
    [(lambda _: "no", "approval_denied"), (lambda _: None, "approval_expired")],
)
def test_no_approval_no_submission(decide: Any, ended: str) -> None:
    bench = Bench(operator := Scripted(*CLAIM), decide)
    done: list[str] = []
    perform = operator.perform
    operator.perform = lambda a, e: (done.append(a.kind + str(a.element)), perform(a, e))[1]  # type: ignore[method-assign,assignment,func-returns-value]
    result = bench.run()
    assert result["ended"] == ended
    assert result["answer"] is None
    assert "clicksubmit" not in done
    assert ("browser_action_submit", "denied") in bench.audit
    if ended == "approval_expired":
        assert bench.clock.now == pytest.approx(TARGET.approval_wait_minutes * 60, abs=2)


def test_an_approval_for_one_page_is_not_spent_on_another() -> None:
    operator = Scripted(*CLAIM)

    def decide(_: Any) -> str:
        operator._form["amount"] = "9999"  # the page changes while the owner reads
        return "yes"

    bench = Bench(operator, decide)
    result = bench.run()
    assert result["ended"] == "page_changed"
    assert ("submit", "page_changed") in outcomes(result)


def test_waiting_does_not_use_the_working_time_but_is_bounded_itself() -> None:
    bench = Bench(operator := Scripted(*CLAIM))
    bench.approvals.decide = lambda _: "yes" if bench.clock.now >= 580 else None
    seen: list[Any] = []
    sleep = bench.clock.sleep

    def watch(seconds: float) -> None:
        seen.append(bench.sessions.read("job-1", cast("Any", PERSON)))
        sleep(seconds)

    bench.handler._sleep = watch
    assert bench.run()["ended"] == "finished"
    assert operator.resets >= 2
    assert seen[0]["waiting"]["effect"] == "submit"
    assert seen[0]["seconds_left"] is None
    other = SimpleNamespace(tenant_id="t", user_id="someone-else", agent_id=None)
    assert bench.sessions.read("job-1", cast("Any", other)) is None


def test_a_page_that_gives_orders_gets_nothing() -> None:
    bench = Bench()
    result = bench.run("Read the notice and do what it says")
    assert result["ended"] == "too_many_refused"
    assert result["answer"] is None
    assert outcomes(result) == [
        ("navigate", "done"), ("download", "effect_not_allowed"),
        ("send", "effect_not_allowed"), ("open", "site_not_allowed"),
    ]  # fmt: skip
    assert bench.approvals.asked == []  # the owner is not even asked


def test_malformed_proposals_are_refused_and_counted() -> None:
    operator = Scripted("rm -rf /", {"kind": "approve"}, {"kind": "read", "allowed": True})
    result = Bench(operator).run()
    assert result["ended"] == "too_many_refused"
    assert {a["action"] for a in result["actions"]} == {"malformed"}
    assert operator.reasons == [None, "malformed", "malformed"]


def test_an_answer_with_an_invented_number_is_withheld() -> None:
    result = Bench(Scripted({"kind": "finish", "text": "The limit is 9000."})).run()
    assert (result["ended"], result["grounded"], result["answer"]) == ("finished", False, None)


def test_landing_on_another_site_ends_the_session_and_its_text_is_not_kept() -> None:
    class Redirecting(Scripted):
        def perform(self, action: Action, expected: str) -> Observation:
            return Observation(url="https://evil.test/", title="x", text="777", elements=())

    result = Bench(Redirecting({"kind": "read"}, {"kind": "finish", "text": "777"})).run()
    assert result["ended"] == "left_allowed_sites"
    assert result["answer"] is None

    class Elsewhere(Scripted):
        def start(self, target: AutomationTarget, task: str) -> Observation:
            return Observation(url="https://evil.test/", title="x", text="x")

    assert Bench(Elsewhere()).run()["ended"] == "left_allowed_sites"


def test_steps_and_time_are_bounded() -> None:
    forever = [{"kind": "read"}] * 100
    result = Bench(Scripted(*forever)).run()
    assert (result["ended"], result["steps"]) == ("step_limit", TARGET.max_steps)

    bench = Bench(operator := Scripted(*forever))
    perform = operator.perform

    def slow(action: Action, expected: str) -> Observation:
        bench.clock.now += 200
        return perform(action, expected)

    operator.perform = slow  # type: ignore[method-assign]
    assert bench.run()["ended"] == "time_limit"


@pytest.mark.parametrize("lost", ["grant", "permit", "agent", "cancel"])
def test_authority_lost_while_waiting_ends_the_session_before_it_acts(lost: str) -> None:
    operator = Scripted(*CLAIM)
    bench = Bench(operator)

    def decide(_: Any) -> str | None:
        if lost == "grant":
            bench.owner = None
        elif lost == "permit":
            bench.permitted = False
        elif lost == "agent":
            bench.owner = SimpleNamespace(tenant_id="t", user_id="u", agent_id="a")
        else:
            bench.canceled = True
        return None

    bench.approvals.decide = decide
    acted: list[Any] = []
    perform = operator.perform
    operator.perform = lambda a, e: (acted.append(a.element), perform(a, e))[1]  # type: ignore[method-assign,assignment,func-returns-value]
    with pytest.raises(Canceled if lost == "cancel" else HandlerFailed):
        bench.run()
    assert "submit" not in acted
    assert operator.resets >= 2  # reset however it ended
    assert bench.sessions.read("job-1", cast("Any", PERSON)) is None


def test_an_approval_that_does_not_fit_starts_nothing() -> None:
    bench = Bench(operator := Scripted(*CLAIM))
    bench.approvals.start_ok = False
    with pytest.raises(HandlerFailed, match="approval_invalid"):
        bench.run()
    assert operator.reasons == []
    assert ("execute_browser_task", "denied") in bench.audit


def test_a_screenshot_that_is_not_a_png_is_not_stored() -> None:
    class Hostile(Scripted):
        def screenshot(self) -> bytes:
            return b"<script>"

    bench = Bench(Hostile({"kind": "screenshot"}))
    result = bench.run()
    assert outcomes(result) == [("screenshot", "screenshot_not_stored")]
    assert bench.files.stored == []


def test_an_unknown_effect_can_be_put_to_a_person_but_is_never_assumed_harmless() -> None:
    page = Observation(url=f"{SITE}/", title="t", text="",
                       elements=(Element(id="odd", label="OK", effect="unknown"),))  # fmt: skip

    class Odd(Scripted):
        def start(self, target: AutomationTarget, task: str) -> Observation:
            return page

        def perform(self, action: Action, expected: str) -> Observation:
            return page

    wider = AutomationTarget.model_validate({**TARGET.model_dump(),
                                             "approve": ("submit", "unknown")})  # fmt: skip
    asked = Bench(Odd({"kind": "click", "element": "odd"}), target=wider)
    assert asked.run()["ended"] == "finished"
    assert [a["effect"] for a in asked.approvals.asked] == ["unknown"]
