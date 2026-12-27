"""ADR-0047 over MCP with real tokens, PostgreSQL and Cedar; Ollama is scripted (no GPU). Not
hardware-verified: how often Qwen4 fits a caller's schema needs a run on the GB10."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens
from tests.services.test_p4_generate_text import FakeOllama
from tests.services.test_p5_documents import finish
from tests.services.test_p45_ask import FakePlanner
from tests.services.test_w2_conversations import live as w2_live

pytestmark = pytest.mark.services
SCHEMA = {"type": "object", "required": ["colour", "lamps"], "properties": {
    "colour": {"type": "string"}, "lamps": {"type": "integer", "minimum": 0}}}  # fmt: skip
PROMPT = "Synthetic: the blue crate holds 12 lamps."


class Scripted(FakeOllama):
    """Answers chat requests from a list, and keeps what it was asked."""

    def __init__(self) -> None:
        super().__init__()
        self.answers: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path != "/api/chat" or not self.answers:
            return super().__call__(request)
        self.chats.append(json.loads(request.content))
        lines = [{"message": {"content": self.answers.pop(0)}, "done": False},
                 {"message": {"content": ""}, "done": True, "eval_count": 5}]  # fmt: skip
        return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


@pytest.fixture
def ollama() -> Scripted:
    return Scripted()


@pytest.fixture
def live(real_settings: Settings, tmp_path: Path, ollama: Scripted) -> Iterator[LiveReal]:
    yield from w2_live.__wrapped__(real_settings, FakePlanner(), ollama, tmp_path)  # type: ignore[attr-defined]


def ask(live: LiveReal, token: str, prompt: str, schema: Any = SCHEMA) -> dict[str, Any]:
    return live.call(token, "generate_structured_output",
                     {"prompt": prompt, "json_schema": json.dumps(schema)})  # fmt: skip


def test_a_valid_answer_a_repaired_one_and_a_withheld_one(
    live: LiveReal, tokens: Tokens, ollama: Scripted
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")

    ollama.answers = ['{"colour": "blue", "lamps": 12}']
    done = finish(live, token, ask(live, token, PROMPT)["structuredContent"])
    assert done["result"] == {"valid": True, "output_json": '{"colour":"blue","lamps":12}',
                              "problems": [], "attempts": 1, "model": "qwen4-35b-a3b"}  # fmt: skip
    sent = ollama.chats[-1]
    assert sent["format"]["additionalProperties"] is False  # the model server is guided too

    ollama.answers = ['{"colour": "blue", "lamps": "twelve"}', '{"colour": "blue", "lamps": 12}']
    done = finish(live, token, ask(live, token, PROMPT + " Again.")["structuredContent"])
    assert (done["result"]["valid"], done["result"]["attempts"]) == (True, 2)
    assert "/lamps type" in ollama.chats[-1]["messages"][-1]["content"]

    ollama.answers = ["It holds twelve lamps.", '{"colour": "blue", "lamps": 12, "extra": 1}']
    done = finish(live, token, ask(live, token, PROMPT + " Once more.")["structuredContent"])
    assert done["result"] == {"valid": False, "output_json": None, "attempts": 2,
                              "problems": ["/ additionalProperties"],
                              "model": "qwen4-35b-a3b"}  # fmt: skip


def test_an_unsupported_schema_starts_nothing(
    live: LiveReal, tokens: Tokens, ollama: Scripted
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    before = len(ollama.chats)
    for bad in ({"type": "object", "properties": {"a": {"type": "string", "pattern": "(a+)+$"}}},
                {"type": "array", "items": {"type": "string"}}):  # fmt: skip
        refused = ask(live, token, PROMPT, bad)
        assert refused["structuredContent"]["code"] == "INVALID_SCHEMA"
    assert len(ollama.chats) == before
    agent = ask(live, tokens.agent(), PROMPT)
    assert agent["structuredContent"]["code"] == "POLICY_DENIED"
