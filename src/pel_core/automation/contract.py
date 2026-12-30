"""What a computer-use agent may propose, and what a controller reports (ADR-0048).

Both sides are untrusted. A proposal must fit ``Action``; a page must fit ``Observation``. The
gate (``judge``) decides from the target's reviewed file and the controller's report, never from
what the agent says an action does.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Protocol
from urllib.parse import urlsplit

from pydantic import Field, StringConstraints, field_validator

from pel_core.automation.targets import AutomationTarget, Effect
from pel_core.schemas import Contract
from pel_core.schemas._base import sha256_hex, stable_json

ActionKind = Literal[
    "open", "read", "type", "click", "screenshot", "send", "delete", "download", "upload",
    "command", "finish",
]  # fmt: skip
ElementId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,39}$")]


def printable(value: str) -> str:
    """Page and agent text is shown to the owner in a terminal: no control characters."""
    return "".join(c if c.isprintable() or c == "\n" else " " for c in value)


class _Untrusted(Contract):
    @field_validator("*", mode="after")
    @classmethod
    def _printable(cls, value: Any) -> Any:
        return printable(value) if isinstance(value, str) else value


class Action(_Untrusted):
    kind: ActionKind
    element: ElementId | None = None
    """For ``click`` and ``type``: an element of the page as the controller reported it."""
    url: Annotated[str, Field(max_length=300)] | None = None
    text: Annotated[str, Field(max_length=800)] = ""
    """What to type, the final answer of ``finish``, or the detail of a refused action."""


class Element(_Untrusted):
    id: ElementId
    label: Annotated[str, Field(max_length=80)]
    effect: Literal["type", "navigate", "submit", "send", "delete", "download", "upload",
                    "unknown"]  # fmt: skip
    """What using it does, as the controller knows it; ``unknown`` when it cannot tell."""
    url: Annotated[str, Field(max_length=300)] | None = None


class FieldValue(_Untrusted):
    element: ElementId
    value: Annotated[str, Field(max_length=800)]


class Observation(_Untrusted):
    url: Annotated[str, Field(max_length=300)]
    title: Annotated[str, Field(max_length=120)]
    text: Annotated[str, Field(max_length=4_000)]
    elements: Annotated[tuple[Element, ...], Field(max_length=40)] = ()
    fields: Annotated[tuple[FieldValue, ...], Field(max_length=20)] = ()
    """The form as it stands: what a submission would send."""

    @property
    def digest(self) -> str:
        return str(sha256_hex(stable_json(self.model_dump(mode="json"))))

    def element(self, element_id: str | None) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)


class ControllerError(Exception):
    """The controller could not act. Carries a safe code only."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Operator(Protocol):
    """One agent with its controller on one target, for one session."""

    simulated: bool

    def start(self, target: AutomationTarget, task: str) -> Observation: ...

    def propose(self, seen: Observation, refused: str | None) -> object:
        """The agent's next action, as untrusted data. ``refused`` says why the last one was."""
        ...

    def perform(self, action: Action, expected: str) -> Observation:
        """Act, only if the page still has the digest ``expected``."""
        ...

    def screenshot(self) -> bytes: ...

    def reset(self) -> None:
        """Forget everything about the session on the target. Called however it ended."""
        ...


def allowed_site(target: AutomationTarget, url: str | None) -> bool:
    if not url or any(c in url for c in "\\\n\t "):
        return False
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname in target.sites
            and parts.netloc == parts.hostname
        )  # no user info, no port, exact lower-case host
    except ValueError:
        return False


Verdict = tuple[Literal["allow", "approve", "refuse"], Effect, str]


def judge(target: AutomationTarget, seen: Observation, action: Action) -> Verdict:
    """(decision, effect, reason). Everything the target's file does not name is refused."""
    effect: Effect
    where = action.url
    if action.kind in ("click", "type"):
        element = seen.element(action.element)
        if element is None:
            return "refuse", "unknown", "no_such_element"
        if (action.kind == "type") != (element.effect == "type"):
            return "refuse", "unknown", "wrong_element"
        effect, where = element.effect, element.url
    elif action.kind == "finish":
        return "refuse", "unknown", "not_an_action"  # the session handles it before judging
    else:
        effect = action.kind
    if (effect in ("open", "navigate") or where is not None) and not allowed_site(target, where):
        return "refuse", effect, "site_not_allowed"
    if effect in target.allow:
        return "allow", effect, "allowed"
    if effect in target.approve:
        return "approve", effect, "needs_approval"
    return "refuse", effect, "effect_not_allowed"
