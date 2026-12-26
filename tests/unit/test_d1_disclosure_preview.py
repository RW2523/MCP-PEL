"""D1 privacy disclosure preview (owner decision 2026-12-26: policy only, no data).

``preview_execution`` said whether a call was permitted and what it would change, but not what
could leave the Spark. Now it also lists the result's fields, its label and where it can go,
taken from the tool's declaration alone: the data is never read, so a preview cannot be used to
probe it, and it costs nothing in the release ledger.
"""

from __future__ import annotations

import ast
from pathlib import Path

from jsonschema import Draft202012Validator

from pel_core.catalog import all_groups
from pel_core.gateway.preview_tools import LEDGER_TOOLS, disclosure
from pel_core.registry.preview import DISCLOSURE_SCHEMA

ROOT = Path(__file__).resolve().parents[2]
GROUPS, _, _ = all_groups()
TOOLS = {d.name: d for _, _, definitions in GROUPS for d in definitions}


def test_every_tool_has_a_valid_declaration_only_disclosure() -> None:
    validator = Draft202012Validator(DISCLOSURE_SCHEMA)
    for definition in TOOLS.values():
        preview = disclosure(definition)
        assert validator.is_valid(preview), definition.name
        assert preview["destinations"][0] == "caller"  # type: ignore[index]


def test_what_could_leave_is_named_per_tool() -> None:
    video = disclosure(TOOLS["generate_video"])
    assert "artifact_id" in video["result_fields"]  # type: ignore[operator]
    assert video["destinations"] == ["caller", "managed_viewer"]
    note = disclosure(TOOLS["send_agent_notification"])
    assert note["destinations"] == ["caller", "outside_spark"]
    aggregate = disclosure(TOOLS["compute_privately"])
    assert aggregate["output_label"] == "L1"
    assert aggregate["ledger_recorded"] is True
    assert aggregate["result_fields"] == ["department", "field", "operation", "value"]
    text = disclosure(TOOLS["generate_text"])
    assert text["output_label"] == "inherits_inputs"
    assert text["ledger_recorded"] is False


def test_the_preview_reads_no_data() -> None:
    """Only the definition goes in: no context, store, ledger or arguments."""
    source = (ROOT / "src/pel_core/gateway/preview_tools.py").read_text()
    tree = ast.parse(source)
    func = next(
        n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "disclosure"
    )
    assert [a.arg for a in func.args.args] == ["definition"]
    names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name)}
    attributes = {n.attr for n in ast.walk(func) if isinstance(n, ast.Attribute)}
    assert not names & {"self", "ctx", "arguments", "request"}
    assert not attributes & {"_store", "_committer", "commit", "query", "execute"}


def test_the_ledger_tools_are_the_ones_the_service_commits() -> None:
    source = (ROOT / "src/pel_core/gateway/service.py").read_text()
    tree = ast.parse(source)
    committing = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and "self._committer.commit(" in ast.unparse(node)
    }
    assert committing == {f"_{name}" for name in LEDGER_TOOLS}
