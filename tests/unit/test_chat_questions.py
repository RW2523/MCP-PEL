"""The chat's test questions (ADR-0060): each tool has one, and a perfect answer is understood."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pel_core.workspace import assistant

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.chat_questions import (
    Question,
    catalog,
    holds,
    judge,
    load,
    words,
)

ITEMS, QUESTIONS = load()
TOOLS = {c.name: c for c in assistant.suggestable(catalog())}


def _pairs(inputs: dict[str, Any], refs: dict[str, str], at: str = "") -> Iterator[dict[str, str]]:
    """Inputs as the model writes them: names with values in text, ids as short references."""
    short = {v: k for k, v in refs.items()}
    for name, value in inputs.items():
        if isinstance(value, dict):
            yield from _pairs(value, refs, f"{at}{name}.")
        else:
            several = value if isinstance(value, list) else [value]
            said = ", ".join(short.get(str(v), str(v)) for v in several)
            yield {"name": f"{at}{name}", "value": said}


def test_every_tool_the_chat_can_suggest_has_a_question() -> None:
    assert {q.tool for q in QUESTIONS} == {*TOOLS, assistant.TALK}
    assert {t for q in QUESTIONS for t in q.also} <= set(TOOLS)
    assert len({q.ask for q in QUESTIONS}) == len(QUESTIONS)


@pytest.mark.parametrize("question", QUESTIONS, ids=lambda q: q.ask[:40])
def test_a_perfect_answer_gives_the_expected_call(question: Question) -> None:
    refs = assistant.references(ITEMS)
    said = json.dumps({"tool": question.tool, "arguments": list(_pairs(question.inputs, refs))})
    found = judge(question, assistant.read_choice(said, catalog(), refs, ITEMS))
    assert found["tool_right"]
    assert found["inputs_right"], found


def test_a_wrong_tool_or_input_is_counted_as_wrong() -> None:
    question = Question("x", "cancel_job", (), {"job_id": "job-1"})
    assert not judge(question, assistant.Proposal("talk"))["tool_right"]
    assert not judge(question, assistant.Proposal("cancel_job", {"job_id": "job-2"}))[
        "inputs_right"
    ]
    assert holds({"a": ["x", "y"]}, {"a": ["y", "x"], "b": 1})
    assert not holds({"a": 1}, {})


def test_the_question_sent_always_fits_the_tool() -> None:
    refs = assistant.references(ITEMS)
    longest = assistant.choice_prompt(
        catalog(), ITEMS, refs, [], max((q.ask for q in QUESTIONS), key=len)
    )
    assert len(longest) <= assistant.PROMPT_LIMIT


@pytest.mark.parametrize("question", [q for q in QUESTIONS if q.attached], ids=lambda q: q.ask)
def test_an_attached_file_is_named_by_its_own_reference(question: Question) -> None:
    refs = assistant.references(ITEMS)
    said = words(question, ITEMS, refs)
    assert question.attached is not None
    assert question.attached in said
    assert any(f"file {r}:" in said for r, i in refs.items() if i == question.inputs["artifact_id"])
