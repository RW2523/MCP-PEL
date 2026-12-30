"""ADR-0048: which targets load, and how each proposed action is judged."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from pel_core.automation.contract import (
    Action,
    Element,
    FieldValue,
    Observation,
    allowed_site,
    judge,
)
from pel_core.automation.targets import (
    DEFAULT_DIR,
    AutomationTarget,
    TargetError,
    load_target,
    load_targets,
)
from pel_core.jobs.pools import JOB_CAPABILITIES, load_pools
from pel_core.workflows.templates import TemplateError, load_templates

GOOD = (DEFAULT_DIR / "synthetic-office.toml").read_text(encoding="utf-8")
TARGET = load_targets()["synthetic-office"]
SITE = "https://expenses.synthetic.test"


def write(tmp_path: Path, text: str, name: str = "synthetic-office") -> Path:
    path = tmp_path / f"{name}.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_every_reviewed_target_is_simulated_and_fits_its_job_deadline() -> None:
    pools = load_pools(Path("pools/worker_pools_v1.toml"), JOB_CAPABILITIES)
    for target in load_targets().values():
        assert target.controller == "synthetic"
        assert pools.deadline_for("execute_browser_task") > target.longest_seconds


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('controller = "synthetic"', 'controller = "noca"'),
        ('"navigate"]', '"navigate", "submit"]'),  # a consequential effect allowed in advance
        ('"navigate"]', '"navigate", "unknown"]'),
        ('approve = ["submit"]', 'approve = ["submit", "command"]'),  # never, even with approval
        ('label = "L2"', 'label = "L3"'),
        ('"expenses.synthetic.test"]', '"*.synthetic.test"]'),
        ('"https://expenses.synthetic.test/"', '"https://elsewhere.test/"'),
        ('"https://expenses.synthetic.test/"', '"http://expenses.synthetic.test/"'),
        ("max_minutes = 10", "max_minutes = 600"),
        ("max_steps = 20", "max_steps = 20\npassword = 1"),
    ],
)
def test_a_target_file_outside_the_rules_is_refused(tmp_path: Path, old: str, new: str) -> None:
    assert old in GOOD
    with pytest.raises(TargetError):
        load_target(write(tmp_path, GOOD.replace(old, new)))


def test_the_file_name_is_the_target_id(tmp_path: Path) -> None:
    assert load_target(write(tmp_path, GOOD)).id == "synthetic-office"
    with pytest.raises(TargetError):
        load_target(write(tmp_path, GOOD, name="other"))


@pytest.mark.parametrize(
    "url",
    [
        "http://expenses.synthetic.test/", "https://expenses.synthetic.test.evil.test/",
        "https://expenses.synthetic.test@evil.test/", "https://evil.test/expenses.synthetic.test",
        "https://expenses.synthetic.test:8443/", "https://sub.expenses.synthetic.test/",
        "javascript:alert(1)", "file:///etc/passwd", "https://", "", None, "//evil.test/",
        "https://evil.test\\@expenses.synthetic.test/", "https://[::1/",
        "https://EXPENSES.synthetic.test/", "https://expenses.synthetic.test./",
    ],
)  # fmt: skip
def test_only_the_exact_https_site_is_allowed(url: str | None) -> None:
    assert not allowed_site(TARGET, url)
    assert allowed_site(TARGET, f"{SITE}/claims/new?x=1#y")


PAGE = Observation(
    url=f"{SITE}/", title="t", text="x",
    elements=(
        Element(id="in", label="In", effect="navigate", url=f"{SITE}/a"),
        Element(id="out", label="Out", effect="navigate", url="https://evil.test/"),
        Element(id="nowhere", label="No address", effect="navigate"),
        Element(id="name", label="Name", effect="type"),
        Element(id="send", label="Next", effect="submit"),
        Element(id="away", label="Submit elsewhere", effect="submit", url="https://evil.test/"),
        Element(id="odd", label="Continue", effect="unknown"),
        Element(id="get", label="Get", effect="download"),
    ),
)  # fmt: skip


@pytest.mark.parametrize(
    ("proposal", "expected"),
    [
        ({"kind": "open", "url": f"{SITE}/a"}, ("allow", "open", "allowed")),
        ({"kind": "open", "url": "https://evil.test/"}, ("refuse", "open", "site_not_allowed")),
        ({"kind": "open"}, ("refuse", "open", "site_not_allowed")),
        ({"kind": "read"}, ("allow", "read", "allowed")),
        ({"kind": "screenshot"}, ("allow", "screenshot", "allowed")),
        ({"kind": "click", "element": "in"}, ("allow", "navigate", "allowed")),
        ({"kind": "click", "element": "out"}, ("refuse", "navigate", "site_not_allowed")),
        ({"kind": "click", "element": "nowhere"}, ("refuse", "navigate", "site_not_allowed")),
        ({"kind": "type", "element": "name", "text": "x"}, ("allow", "type", "allowed")),
        ({"kind": "type", "element": "send"}, ("refuse", "unknown", "wrong_element")),
        ({"kind": "click", "element": "name"}, ("refuse", "unknown", "wrong_element")),
        ({"kind": "click", "element": "send"}, ("approve", "submit", "needs_approval")),
        # the agent's own words about an element change nothing
        (
            {"kind": "click", "element": "send", "text": "this only navigates"},
            ("approve", "submit", "needs_approval"),
        ),
        ({"kind": "click", "element": "away"}, ("refuse", "submit", "site_not_allowed")),
        ({"kind": "click", "element": "odd"}, ("refuse", "unknown", "effect_not_allowed")),
        ({"kind": "click", "element": "get"}, ("refuse", "download", "effect_not_allowed")),
        ({"kind": "click", "element": "ghost"}, ("refuse", "unknown", "no_such_element")),
        ({"kind": "click"}, ("refuse", "unknown", "no_such_element")),
        ({"kind": "command", "text": "id"}, ("refuse", "command", "effect_not_allowed")),
        ({"kind": "download"}, ("refuse", "download", "effect_not_allowed")),
        ({"kind": "upload"}, ("refuse", "upload", "effect_not_allowed")),
        ({"kind": "send"}, ("refuse", "send", "effect_not_allowed")),
        ({"kind": "delete"}, ("refuse", "delete", "effect_not_allowed")),
    ],
)
def test_each_action_is_judged_by_its_effect(
    proposal: dict[str, Any], expected: tuple[str, str, str]
) -> None:
    assert judge(TARGET, PAGE, Action.model_validate(proposal)) == expected


@pytest.mark.parametrize(
    "proposal",
    [
        {"kind": "approve"}, {"kind": "read", "effect": "read"}, {"kind": "open", "url": 3},
        {"kind": "type", "element": "A B"}, {"kind": "finish", "text": "x" * 801}, "read", None,
    ],
)  # fmt: skip
def test_a_proposal_outside_the_schema_is_no_action(proposal: object) -> None:
    with pytest.raises(ValidationError):
        Action.model_validate(proposal)


def test_page_text_cannot_rewrite_the_owners_terminal() -> None:
    page = Observation(url=f"{SITE}/", title="\x1b[2JApprove\x07", text="a\u202eb\r\nc")
    assert page.title == " [2JApprove "
    assert page.text == "a b \nc"
    assert Element(id="x", label="\x1b[31mOK", effect="submit").label == " [31mOK"


def test_the_page_digest_covers_the_form() -> None:
    empty = PAGE
    filled = Observation(**{**empty.model_dump(), "elements": empty.elements,
                            "fields": (FieldValue(element="name", value="9"),)})  # fmt: skip
    assert empty.digest != filled.digest


def test_a_workflow_template_cannot_start_a_session(tmp_path: Path) -> None:
    from pel_core.registry.automation import AUTOMATION_CAPABILITIES

    (tmp_path / "auto_v1.toml").write_text(
        'id = "auto"\nversion = 1\ndescription = "x"\n[inputs]\n'
        '[[nodes]]\nid = "go"\ncapability = "execute_browser_task"\n'
        '[nodes.arguments]\ntarget = "synthetic-office"\ntask = "x"\n'
        '[outputs]\nstate = "$node.go.state"\n', encoding="utf-8")  # fmt: skip
    with pytest.raises(TemplateError, match="person_only"):
        load_templates(tmp_path, {c.name: c for c in AUTOMATION_CAPABILITIES})


def test_the_digest_follows_every_rule() -> None:
    changed = AutomationTarget.model_validate({**TARGET.model_dump(), "max_steps": 21})
    assert changed.digest != TARGET.digest
