"""The ``execute_browser_task`` job (ADR-0048): one session of an untrusted agent on one target.

Before every step the person's grant and the tool's policy are asked again. Each proposal is
judged from the target's file and the controller's report (``judge``): allowed, refused, or put
to the owner as an approval bound to that exact action on that exact page. The controller acts
only while the page still has the approved digest. However the session ends, the target is reset.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from pydantic import ValidationError

from pel_core.agents.runner import numbers
from pel_core.approvals import ApprovalStore
from pel_core.artifacts import ArtifactRefused, ArtifactStore
from pel_core.automation.contract import (
    Action,
    ControllerError,
    Observation,
    Operator,
    allowed_site,
    judge,
)
from pel_core.automation.synthetic import SyntheticOperator
from pel_core.automation.targets import AutomationTarget
from pel_core.jobs.ask import Owners
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.media.png import sanitize_png
from pel_core.schemas import TrustedContext
from pel_core.schemas._base import sha256_hex, stable_json

EXECUTE_BROWSER_TASK = "execute_browser_task"
ACTION_APPROVAL = "automation_action"
MAX_TASK_CHARS = 1_000
MAX_REFUSED = 3
MAX_SCREENSHOTS = 8
SCREENSHOT_TTL = timedelta(hours=1)
POLL_SECONDS = 1.0
ENDINGS = (
    "finished", "approval_denied", "approval_expired", "too_many_refused", "step_limit",
    "time_limit", "left_allowed_sites", "page_changed",
)  # fmt: skip

OwnerKey = tuple[str, str]


def start_digest(target: AutomationTarget, task: str, ctx: TrustedContext) -> str:
    """What an approval to start exactly this task on exactly this target is bound to. The
    target's digest covers its rules and limits, so a changed file needs a new approval."""
    return str(sha256_hex(stable_json({
        "kind": EXECUTE_BROWSER_TASK, "target": target.id, "target_digest": target.digest,
        "task": task, "owner": [ctx.tenant_id, ctx.user_id, ctx.agent_id],
    })))  # fmt: skip


@dataclass
class _Live:
    owner: OwnerKey
    target: AutomationTarget
    simulated: bool
    ends_at: float
    step: int = 0
    waiting: dict[str, Any] | None = None
    actions: list[dict[str, Any]] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)


class AutomationSessions:
    """Progress of running sessions, in memory only, for their own person. Thread-safe."""

    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._live: dict[str, _Live] = {}
        self._lock = threading.Lock()
        self.monotonic = monotonic

    def open(self, session_id: str, live: _Live) -> None:
        with self._lock:
            self._live[session_id] = live

    def close(self, session_id: str) -> None:
        with self._lock:
            self._live.pop(session_id, None)

    def change(self, session_id: str, **values: Any) -> None:
        with self._lock:
            live = self._live[session_id]
            for name, value in values.items():
                setattr(live, name, value)

    def add(self, session_id: str, action: dict[str, Any]) -> None:
        with self._lock:
            self._live[session_id].actions.append(action)

    def read(self, session_id: str, ctx: TrustedContext) -> dict[str, Any] | None:
        with self._lock:
            live = self._live.get(session_id)
            if live is None or live.owner != (ctx.tenant_id, ctx.user_id):
                return None
            left = None  # the clock stands still while a person decides
            if live.waiting is None:
                left = max(0, round(live.ends_at - self.monotonic()))
            return {
                "target": live.target.id, "simulated": live.simulated, "step": live.step,
                "max_steps": live.target.max_steps, "seconds_left": left,
                "waiting": dict(live.waiting) if live.waiting else None,
                "actions": [dict(a) for a in live.actions],
                "screenshots": list(live.screenshots),
            }  # fmt: skip


class _Ended(Exception):
    def __init__(self, how: str) -> None:
        super().__init__(how)
        self.how = how


def synthetic_operator(target: AutomationTarget) -> Operator:
    return SyntheticOperator()  # the loader accepts no other controller


class BrowserTask:
    """The job handler."""

    def __init__(
        self,
        *,
        targets: Mapping[str, AutomationTarget],
        owners: Owners,
        approvals: ApprovalStore,
        artifacts: ArtifactStore,
        permits: Callable[[TrustedContext, str], bool | None],
        record: Callable[[TrustedContext, str, str], None],
        sessions: AutomationSessions,
        operator: Callable[[AutomationTarget], Operator] = synthetic_operator,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._targets = targets
        self._owners = owners
        self._approvals = approvals
        self._artifacts = artifacts
        self._permits = permits
        self._record = record
        self._sessions = sessions
        self._operator = operator
        self._sleep = sleep

    def _authority(self, job: Job, should_cancel: Callable[[], bool]) -> TrustedContext:
        """Asked before every step and while waiting: canceled, revoked or no longer permitted
        ends the session."""
        if should_cancel():
            raise Canceled
        ctx = self._owners.resolve_job_owner(
            user_id=job.user_id, tenant_id=job.tenant_id, agent_id=job.agent_id,
            client_id=job.client_id, grant_id=job.grant_id, job_id=job.id, until=job.deadline,
        )  # fmt: skip
        if ctx is None or ctx.agent_id is not None:
            raise HandlerFailed("not_authorized")
        if self._permits(ctx, EXECUTE_BROWSER_TASK) is not True:
            self._record(ctx, EXECUTE_BROWSER_TASK, "denied")
            raise HandlerFailed("not_authorized")
        return ctx

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        target = self._targets.get(str(job.request.get("target")))
        task, approval = job.request.get("task"), job.request.get("approval_id")
        if (
            target is None or not isinstance(approval, str) or not isinstance(task, str)
            or not 0 < len(task) <= MAX_TASK_CHARS
        ):  # fmt: skip
            raise HandlerFailed("bad_inputs")
        ctx = self._authority(job, should_cancel)
        digest = start_digest(target, task, ctx)
        if not (
            self._approvals.valid_for(approval, ctx, digest, job.id)
            or self._approvals.consume(approval, ctx, digest, job.id)
        ):
            self._record(ctx, EXECUTE_BROWSER_TASK, "denied")
            raise HandlerFailed("approval_invalid")
        self._record(ctx, EXECUTE_BROWSER_TASK, "allowed")
        operator = self._operator(target)
        live = _Live(
            owner=(ctx.tenant_id, ctx.user_id), target=target, simulated=operator.simulated,
            ends_at=self._sessions.monotonic() + target.max_minutes * 60,
        )  # fmt: skip
        self._sessions.open(job.id, live)
        run = _Run(self, job, target, task, operator, live, should_cancel)
        try:
            answer, ended = run.steps()
        finally:
            self._sessions.close(job.id)
            operator.reset()
        known = numbers(run.read_text) | numbers(task)
        grounded = answer is not None and numbers(answer) <= known
        return {
            "target": target.id, "simulated": operator.simulated, "ended": ended,
            "answer": answer if grounded else None, "grounded": grounded, "label": target.label,
            "steps": live.step, "actions": live.actions, "screenshots": live.screenshots,
        }  # fmt: skip


def _parsed(proposal: object) -> Action | None:
    try:
        return Action.model_validate(proposal)
    except ValidationError:
        return None


@dataclass
class _Run:
    """One session's loop."""

    parts: BrowserTask
    job: Job
    target: AutomationTarget
    task: str
    operator: Operator
    live: _Live
    should_cancel: Callable[[], bool]
    waited: float = 0.0
    read_text: str = ""

    def steps(self) -> tuple[str | None, str]:
        """(the agent's answer, how the session ended)."""
        parts = self.parts
        refused: str | None = None
        refusals = 0
        try:
            seen = self._arrived(self.operator.start(self.target, self.task))
            while True:
                ctx = parts._authority(self.job, self.should_cancel)
                if parts._sessions.monotonic() >= self.live.ends_at:
                    raise _Ended("time_limit")
                if self.live.step >= self.target.max_steps:
                    raise _Ended("step_limit")
                parts._sessions.change(self.job.id, step=self.live.step + 1)
                action = _parsed(self.operator.propose(seen, refused))
                verdict, effect, reason = "refuse", "unknown", "malformed"
                if action is not None:
                    if action.kind == "finish":
                        return action.text or None, "finished"
                    verdict, effect, reason = judge(self.target, seen, action)
                if verdict == "approve" and action is not None:
                    ctx = self._ask(ctx, seen, action, effect)
                if verdict != "refuse" and action is not None:
                    try:
                        seen, refused = self._act(ctx, action, seen), None
                    except ControllerError as error:
                        if error.code == "page_changed":  # never act on a page nobody judged
                            self._note(ctx, action, effect, "page_changed")
                            raise _Ended("page_changed") from None
                        reason = error.code
                    except ArtifactRefused:
                        reason = "screenshot_not_stored"
                    else:
                        self._note(ctx, action, effect, "done")
                        if not allowed_site(self.target, seen.url):
                            raise _Ended("left_allowed_sites")
                        continue
                refused = reason
                refusals += 1
                self._note(ctx, action, effect, reason)
                if refusals >= MAX_REFUSED:
                    raise _Ended("too_many_refused")
        except _Ended as ended:
            return None, ended.how

    def _arrived(self, seen: Observation) -> Observation:
        if not allowed_site(self.target, seen.url):
            raise _Ended("left_allowed_sites")
        self.read_text += "\n" + seen.text
        return seen

    def _note(self, ctx: TrustedContext, action: Action | None, effect: str, outcome: str) -> None:
        """For the person: what kind of action and what became of it, never page content."""
        self.parts._sessions.add(self.job.id, {
            "n": self.live.step, "action": action.kind if action else "malformed",
            "effect": effect, "outcome": outcome,
        })  # fmt: skip
        self.parts._record(
            ctx, f"browser_action_{effect}", "allowed" if outcome == "done" else "denied"
        )

    def _act(self, ctx: TrustedContext, action: Action, seen: Observation) -> Observation:
        after = self.operator.perform(action, seen.digest)
        if allowed_site(self.target, after.url):  # text from elsewhere is not kept
            self.read_text += "\n" + after.text
            if action.kind == "screenshot":
                self._screenshot(ctx)
        return after

    def _screenshot(self, ctx: TrustedContext) -> None:
        if len(self.live.screenshots) >= MAX_SCREENSHOTS:
            raise ArtifactRefused("too many screenshots")
        try:
            data, _ = sanitize_png(self.operator.screenshot())
        except ValueError:
            raise ArtifactRefused("not a clean PNG") from None
        record = self.parts._artifacts.put(
            ctx, data, media_type="image/png", label=self.target.label, ttl=SCREENSHOT_TTL,
            job_id=self.job.id,
        )  # fmt: skip
        self.parts._sessions.change(self.job.id, screenshots=[*self.live.screenshots, record.id])

    def _ask(
        self, ctx: TrustedContext, seen: Observation, action: Action, effect: str
    ) -> TrustedContext:
        """Put this exact action to the owner and wait. Returns the authority to act under."""
        parts = self.parts
        element = seen.element(action.element)
        scope = {
            "action": ACTION_APPROVAL, "session": self.job.id, "step": self.live.step,
            "target": self.target.id, "simulated": self.operator.simulated, "effect": effect,
            "page": seen.url, "page_title": seen.title,
            "element": element.label if element else None, "address": action.url,
            "text": action.text, "form": {f.element: f.value for f in seen.fields},
            "page_digest": seen.digest,
        }  # fmt: skip
        digest = str(sha256_hex(stable_json({
            "kind": ACTION_APPROVAL, "scope": scope, "proposal": action.model_dump(mode="json"),
            "target_digest": self.target.digest,
            "owner": [ctx.tenant_id, ctx.user_id, ctx.agent_id],
        })))  # fmt: skip
        left = self.target.approval_wait_minutes * 60 - self.waited
        if left <= 0:
            raise _Ended("approval_expired")
        approval = parts._approvals.request(ctx, digest, scope, ttl=timedelta(seconds=left))
        started = parts._sessions.monotonic()
        parts._sessions.change(self.job.id, waiting={
            "approval_id": approval, "effect": effect, "seconds": round(left)})  # fmt: skip
        try:
            while True:
                ctx = parts._authority(self.job, self.should_cancel)
                state = parts._approvals.state(ctx, digest)
                if state.denied:
                    self._note(ctx, action, effect, "approval_denied")
                    raise _Ended("approval_denied")
                if state.usable is not None:
                    if parts._approvals.consume(state.usable, ctx, digest, self.job.id):
                        return ctx
                    raise _Ended("approval_expired")
                if parts._sessions.monotonic() - started >= left:
                    self._note(ctx, action, effect, "approval_expired")
                    raise _Ended("approval_expired")
                parts._sleep(POLL_SECONDS)
        finally:
            spent = parts._sessions.monotonic() - started
            self.waited += spent
            parts._sessions.change(self.job.id, waiting=None, ends_at=self.live.ends_at + spent)
