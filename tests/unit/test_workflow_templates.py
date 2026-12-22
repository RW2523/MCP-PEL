"""P6.1 workflow template validator: every rule refuses what it should."""

from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

import pytest

from pel_core.registry.builtin import BUILTIN_CAPABILITIES
from pel_core.registry.documents import DOCUMENT_CAPABILITIES
from pel_core.registry.egress_tools import (
    PROPOSE_MEETING_TIMES,
    SEND_AGENT_NOTIFICATION,
    news_capability,
)
from pel_core.registry.jobs import INFERENCE_CAPABILITIES, VISION_CAPABILITIES
from pel_core.registry.presentations import EXTRACT_PRESENTATION
from pel_core.workflows import TemplateError, WorkflowTemplate, load_templates, validate_template

REPO = Path(__file__).resolve().parents[2]
CAPS = {
    c.name: c
    for c in (
        *BUILTIN_CAPABILITIES, *INFERENCE_CAPABILITIES, *DOCUMENT_CAPABILITIES,
        *VISION_CAPABILITIES, EXTRACT_PRESENTATION, news_capability(["hacker_news"]),
        SEND_AGENT_NOTIFICATION, PROPOSE_MEETING_TIMES,
    )
}  # fmt: skip
RAW = tomllib.loads((REPO / "workflows" / "department_brief_v1.toml").read_text())


def template(change: Any = None) -> WorkflowTemplate:
    raw = copy.deepcopy(RAW)
    if change:
        change(raw)
    return WorkflowTemplate.model_validate(raw, strict=False)


def node(raw: dict[str, Any], node_id: str) -> dict[str, Any]:
    found: dict[str, Any] = next(n for n in raw["nodes"] if n["id"] == node_id)
    return found


def test_the_repository_template_is_valid() -> None:
    loaded = load_templates(REPO / "workflows", CAPS)
    assert set(loaded) == {
        "department_brief_v1", "department_brief_reviewed_v1", "review_presentation_v1",
        "news_digest_v1", "meeting_proposals_v1",
    }  # fmt: skip
    # E5a (ADR-0025): the review falls back at each model step, and is not gated.
    review = loaded["review_presentation_v1"]
    assert review.gated == []
    assert {n.id: n.fallback for n in review.nodes if n.fallback} == {
        "look": "look_none", "review": "review_fixed"
    }  # fmt: skip
    assert loaded["department_brief_reviewed_v1"].gated == ["brief", "brief_fixed"]
    assert len(loaded["department_brief_v1"].digest) == 64


def test_templates_needing_absent_capabilities_are_skipped_only_when_asked() -> None:
    builtin_only = {c.name: c for c in BUILTIN_CAPABILITIES}
    assert load_templates(REPO / "workflows", builtin_only, skip_unavailable=True) == {}
    with pytest.raises(TemplateError, match="unknown_capability"):
        load_templates(REPO / "workflows", builtin_only)


def narrow_the_primary(raw: dict[str, Any]) -> None:
    """The primary depends on one node; its fallback still depends on two."""
    brief = node(raw, "brief")
    brief["depends_on"] = ["average"]
    brief["arguments"]["prompt"] = "{{node.average.result.value}}"


CASES = [
    ("cycle", lambda r: node(r, "average").update(depends_on=["brief"])),
    ("dangling_edge", lambda r: node(r, "brief").update(depends_on=["average", "ghost"])),
    ("dangling_edge", lambda r: node(r, "brief").update(depends_on=["brief"])),
    ("undeclared_dependency", lambda r: node(r, "brief").update(depends_on=["average"])),
    ("unknown_input", lambda r: node(r, "policy")["arguments"].update(query="$input.ghost")),
    ("unknown_capability", lambda r: node(r, "policy").update(capability="run_sql")),
    ("unknown_argument", lambda r: node(r, "policy")["arguments"].update(path="/etc/passwd")),
    (
        "type_mismatch",
        lambda r: node(r, "average")["arguments"]["parameters"].update(department="$input.topic"),
    ),
    ("type_mismatch", lambda r: node(r, "average")["arguments"].update(resource="$input.topic")),
    (
        "unknown_output_path",
        lambda r: node(r, "brief")["arguments"].update(prompt="{{node.average.result.salaries}}"),
    ),
    ("fallback_sees_more", lambda r: narrow_the_primary(r)),
    ("dangling_fallback", lambda r: node(r, "brief").update(fallback="ghost")),
    ("bad_transform", lambda r: node(r, "brief_fixed")["arguments"].update(extra="x")),
    ("bad_output", lambda r: r["outputs"].update(brief="$node.brief_fixed.result.text")),
    ("bad_output", lambda r: r["outputs"].update(brief="$input.topic")),
    ("unknown_output_path", lambda r: r["outputs"].update(brief="$node.brief.result.secret")),
    (
        "node_count",
        lambda r: r["nodes"].extend(
            [{"id": f"extra{i}", "capability": "list_capabilities"} for i in range(6)]
        ),
    ),
    (
        "too_deep",
        lambda r: r["nodes"].extend(
            [
                {
                    "id": "d1",
                    "capability": "format_text",
                    "depends_on": ["brief"],
                    "arguments": {"text": "x"},
                },
                {
                    "id": "d2",
                    "capability": "format_text",
                    "depends_on": ["d1"],
                    "arguments": {"text": "x"},
                },
                {
                    "id": "d3",
                    "capability": "format_text",
                    "depends_on": ["d2"],
                    "arguments": {"text": "x"},
                },
            ]
        ),
    ),
]


@pytest.mark.parametrize(("reason", "change"), CASES)
def test_invalid_templates_are_refused(reason: str, change: Any) -> None:
    with pytest.raises(TemplateError, match=reason):
        validate_template(template(change), CAPS)


def test_an_array_never_fills_a_single_value_whole() -> None:
    def change(raw: dict[str, Any]) -> None:
        node(raw, "brief")["arguments"]["prompt"] = "$node.policy.result.results[*].excerpt"

    with pytest.raises(TemplateError, match="type_mismatch"):
        validate_template(template(change), CAPS)


def test_duplicate_and_misnamed_template_files_are_refused(tmp_path: Path) -> None:
    source = (REPO / "workflows" / "department_brief_v1.toml").read_text()
    (tmp_path / "other_name.toml").write_text(source)
    with pytest.raises(TemplateError, match="file_name_mismatch"):
        load_templates(tmp_path, CAPS)
