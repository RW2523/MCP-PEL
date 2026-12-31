"""Remediation of 2026-12-31, security findings, offline. Each test fails on the code at bd6dcab.

S1 a stored result leaves only through one check, also when a repeated call finds a finished job;
S2 a number in a question becomes a threshold only when it can be nothing else;
S4 a page's automatic requests do not keep an idle session open;
S6 an emergency stop does not wait for an application that is still starting;
S7 every scratch folder of a confined step is cleaned after a crash.
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from starlette.requests import Request
from tests.unit.test_final_security import ctx
from tests.unit.test_pcad import AVERAGE, PLAN
from tests.unit.test_remediation_security import ASK_RESULT, tools
from tests.unit.test_stabilization_outputs import _job

from pel_core.adapters.lifecycle import AppState, LifecycleManager, NotReady
from pel_core.adapters.mock import MockAdapter
from pel_core.clock import utc_now
from pel_core.errors import PelError
from pel_core.planner import Intent, PlanOutcome, ValidatedStep
from pel_core.planner.pcad import comparison_in, variants
from pel_core.schemas import ErrorCode
from pel_core.web import session as web_session
from pel_core.web.session import OidcClient, Session, SessionStore
from pel_core.web.signin import SignIn

# --- S1: results -------------------------------------------------------------------------------


def test_a_repeated_call_is_refused_a_result_its_caller_may_no_longer_have() -> None:
    jobs = tools(_job("ask", ASK_RESULT), lambda who, name: name != "compute_privately")
    with pytest.raises(PelError) as raised:
        jobs.wait_for(ctx(), "job-" + "0" * 32, 0)
    assert raised.value.code is ErrorCode.POLICY_DENIED


def test_without_a_policy_a_repeated_call_gets_no_result() -> None:
    with pytest.raises(PelError):
        tools(_job("ask", ASK_RESULT)).wait_for(ctx(), "job-" + "0" * 32, 0)


def test_a_repeated_call_still_gets_a_result_its_caller_may_have() -> None:
    jobs = tools(_job("ask", ASK_RESULT), lambda who, name: True)
    payload: Any = jobs.wait_for(ctx(), "job-" + "0" * 32, 0)
    assert payload["result"]["answer"] == "x"


def test_every_finished_result_leaves_through_the_same_check() -> None:
    """Structure: only ``_released`` may turn a job into a public result."""
    source = Path("src/pel_core/gateway/job_tools.py").read_text()
    assert len(re.findall(r"_public_result\(", source)) == 2  # its definition and one use


# --- S2: numbers in a question -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Answer in less than 50 words: is the average high in engineering?", None),
        ("What is the average salary in engineering? Use fewer than 3 sentences.", None),
        ("Answer in under 20 words. Is the average above 120,000?", ("above", 120000)),
        ("Is the average above 120 thousand?", ("above", 120000)),
        ("Is the average above 120k?", ("above", 120000)),
        ("Is the total above 1.5 million?", ("above", 1500000)),
        ("Is the total above $2M?", ("above", 2000000)),
        ("Is the total above 2.5 billion dollars", ("above", 2500000000)),
        ("Is the average above 99.5?", None),  # not a whole number: no exact threshold
        ("Is the average more than 20% higher in sales?", None),
        ("Is the average above 10 percent of the total?", None),
        ("Is the average above 120000 for people with less than 5 years of service?", None),
        ("Is engineering above 100000 and is sales above 90000?", None),
        ("Is engineering above 100,000 and sales above 100000?", ("above", 100000)),
        ("How did the average change over 2025?", None),
        ("What is the average in engineering, and is it above 120000?", None),
        ("Is the average above 10000 per month?", None),
        ("Is the average above 120000 per year?", ("above", 120000)),
        ("Is the average above 120,000 in engineering", ("above", 120000)),
        ("Is the average above 12-15?", None),
        ("Is the average above 100 000?", None),  # a space inside the number: not read as 100
        ("Is it above 1,20?", None),
    ],
)
def test_a_number_is_a_threshold_only_when_it_can_be_nothing_else(
    text: str, expected: object
) -> None:
    assert comparison_in(text) == expected


def test_one_comparison_never_stands_in_for_two_different_measures() -> None:
    count = ValidatedStep("compute_privately", {**AVERAGE.arguments, "operation": "count"})
    both = PlanOutcome(Intent.PRIVATE_AGGREGATE, (AVERAGE, count), None)
    question = "Is the average above 100000 and how is the size of engineering?"
    assert [c.name for c in variants(both, question)] == ["planned"]
    assert [c.name for c in variants(PLAN, "Is the average above 100000?")] == [
        "planned", "predicate"]  # fmt: skip


# --- S4: idle sessions -------------------------------------------------------------------------


def _store(now: list[float]) -> tuple[SignIn, SessionStore]:
    oidc = OidcClient(client_id="c", client_secret="x",  # noqa: S106
                      authorization_endpoint="https://idp.example/a",
                      token_endpoint="http://127.0.0.1:1/t",  # noqa: S106
                      redirect_uri="http://127.0.0.1/cb", scope="s")  # fmt: skip

    class Known:
        def verify(self, token: str) -> str:
            return token

        def resolve_verified(self, token: object) -> object:
            return ctx()

    store = SessionStore(oidc=oidc, verifier=Known(), resolver=Known(),  # type: ignore[arg-type]
                         monotonic=lambda: now[0])  # fmt: skip
    store._sessions["s"] = Session(id="s", csrf="c", access_token="a", refresh_token=None,  # noqa: S106
                                   access_expires=1e9, created=0, last_seen=0)  # fmt: skip
    signin = SignIn(sessions=store, session_cookie="pel", state_cookie="st", prefix="/workspace",
                    origin="http://127.0.0.1")  # fmt: skip
    return signin, store


def _request(background: bool) -> Request:
    headers = [(b"cookie", b"pel=s")]
    if background:
        headers.append((b"x-pel-background", b"1"))
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers,
                    "query_string": b""})  # fmt: skip


def test_automatic_requests_do_not_keep_an_idle_session_open() -> None:
    now = [0.0]
    signin, store = _store(now)
    while now[0] <= web_session.IDLE_SECONDS:
        assert signin.identify(_request(background=True)) is not None
        now[0] += 20
    assert signin.identify(_request(background=True)) is None
    assert store._sessions == {}


def test_what_a_person_does_keeps_the_session_open() -> None:
    now = [0.0]
    signin, _ = _store(now)
    for _ in range(4):
        now[0] += web_session.IDLE_SECONDS - 60
        assert signin.identify(_request(background=False)) is not None


# --- S6: the emergency stop --------------------------------------------------------------------


class SlowStart(MockAdapter):
    """An application whose start takes long, until something stops it."""

    def __init__(self) -> None:
        super().__init__()
        self.stopped = threading.Event()
        self.began = threading.Event()

    def start(self) -> None:
        self.began.set()
        self.stopped.wait(20)
        if self.stopped.is_set():
            raise RuntimeError("stopped while starting")
        super().start()

    def stop(self) -> None:
        self.stopped.set()
        super().stop()


def test_an_emergency_stop_ends_an_application_that_is_still_starting() -> None:
    adapter = SlowStart()
    lifecycle = LifecycleManager({"mock-app": adapter}, utc_now)
    refused: list[str] = []

    def job() -> None:
        try:
            lifecycle.ensure_ready("mock-app", "job-1")
        except NotReady as error:
            refused.append(error.reason)

    thread = threading.Thread(target=job)
    thread.start()
    assert adapter.began.wait(5)
    started = time.monotonic()
    lifecycle.emergency_stop()
    assert time.monotonic() - started < 5
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert refused
    assert lifecycle.state("mock-app") is not AppState.READY
    # Nothing starts again while the stop holds.
    lifecycle.halted = lambda: True
    with pytest.raises(NotReady, match="emergency_stop"):
        lifecycle.ensure_ready("mock-app", "job-2")


# --- S7: scratch folders -----------------------------------------------------------------------


def test_every_scratch_root_in_the_code_is_cleaned_after_a_crash() -> None:
    from pel_core.sandbox.cleanup import WORK_FOLDERS

    used = set()
    for path in Path("src/pel_core").rglob("*.py"):
        used |= set(re.findall(r"mcp-pel/work/([a-z-]+)", path.read_text()))
        used |= set(re.findall(r'"mcp-pel" / "work" / "([a-z-]+)"', path.read_text()))
        used |= set(re.findall(r'work_root\("([a-z-]*)"\)', path.read_text())) - {""}
    assert used == set(WORK_FOLDERS)
