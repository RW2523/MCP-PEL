"""An answer shown while it is written (ADR-0063): only a plain written answer, only to its owner,
authorized and audited, in memory only, and never changing what the finished job returns."""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx2
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tests.unit.test_generate_text_handler import GRANT, StubLifecycle, job
from tests.unit.test_isolated_steps import chat, signed, step
from tests.unit.test_w2_conversations import FakeGateway

from pel_core.adapters import RunResult, live
from pel_core.adapters.live import MAX_LIVE_CHARS, LiveTexts
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.errors import PelError
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.inference import GenerateText
from pel_core.sandbox.confine import landlock_abi
from pel_core.sandbox.runner import SandboxFailed, _collect
from pel_core.schemas import ErrorCode, ReasonCode, TrustedContext
from pel_core.settings import Settings
from pel_core.workspace.conversations import MemoryConversations
from pel_core.workspace.manager import ConversationManager


def test_a_text_is_kept_only_while_its_attempt_runs() -> None:
    texts = LiveTexts()
    with texts.writing("job-1") as add:
        assert texts.read("job-1") is None  # no word yet
        add("Hello")
        add(" there")
        assert texts.read("job-1") == "Hello there"
        assert texts.read("job-2") is None
    assert texts.read("job-1") is None


def test_an_earlier_attempt_cannot_write_into_the_next_one() -> None:
    texts = LiveTexts()
    first = texts.writing("job-1")
    late = first.__enter__()
    with texts.writing("job-1") as add:
        late("old words")
        add("new")
        first.__exit__(None, None, None)  # the old attempt ends late
        assert texts.read("job-1") == "new"


def test_a_text_is_bounded() -> None:
    texts = LiveTexts()
    with texts.writing("job-1") as add:
        add("a" * (MAX_LIVE_CHARS - 1))
        add("bcd")
        add("e")
        assert texts.read("job-1") == "a" * (MAX_LIVE_CHARS - 1) + "b"


def test_nothing_leaves_when_the_first_reading_cannot_be_audited() -> None:
    texts = LiveTexts()
    written: list[int] = []

    def broken() -> None:
        raise RuntimeError("audit down")

    with texts.writing("job-1") as add:
        add("x")
        for _ in range(2):
            with pytest.raises(RuntimeError):
                texts.audit_once("job-1", broken)
        texts.audit_once("job-1", lambda: written.append(1))
        texts.audit_once("job-1", lambda: written.append(2))
    assert written == [1]


class Writes:
    """An adapter that writes two pieces and looks at what a reader sees in between."""

    def __init__(self, look: Callable[[], str | None]) -> None:
        self.look = look
        self.seen: list[str | None] = []

    def execute(self, operation: str, parameters: Mapping[str, Any], grant: SignedGrant | None,
                *, should_cancel: Callable[[], bool] = lambda: False) -> RunResult:  # fmt: skip
        for piece in ("Two ", "words"):
            live.emit(piece)
            self.seen.append(self.look())
        return RunResult(output={"text": "Two words", "completion_tokens": 2})


def test_the_handler_shares_the_text_as_it_grows_and_forgets_it_at_the_end() -> None:
    texts = LiveTexts()
    one = job()
    adapter = Writes(lambda: texts.read(one.id))
    handler = GenerateText(StubLifecycle(adapter), texts=texts)  # type: ignore[arg-type]
    assert handler(one, lambda: False, GRANT)["text"] == "Two words"
    assert adapter.seen == ["Two ", "Two words"]
    assert texts.read(one.id) is None
    assert live.listener() is None


def test_switched_off_nothing_is_kept_or_sent() -> None:
    adapter = Writes(lambda: None if live.listener() is None else "someone listens")
    GenerateText(StubLifecycle(adapter))(job(), lambda: False, GRANT)  # type: ignore[arg-type]
    assert adapter.seen == [None, None]
    assert Settings.model_fields["stream_text_answers"].default is False


# --- the confined step's own output --------------------------------------------------------------


def run(code: str, pieces: list[str] | None, limit: int = 1000) -> dict[str, Any]:
    add = None if pieces is None else pieces.append
    with subprocess.Popen(  # noqa: S603 - this interpreter, a fixed script
        [sys.executable, "-I", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as child:
        try:
            return _collect(child, b"{}", lambda: False, 20, limit, on_piece=add)
        finally:
            child.kill()


END = "print(json.dumps({'ok': True, 'result': {'text': 'ab'}}), end='')"


def test_pieces_arrive_in_order_and_the_result_is_unchanged() -> None:
    said: list[str] = []
    lines = (
        "import json\nfor c in ('a', 'b\\n', 'é'): print(json.dumps({'piece': c}), flush=True)\n"
    )
    assert run(lines + END, said) == {"text": "ab"}
    assert said == ["a", "b\n", "é"]


@pytest.mark.parametrize("line", ["hello", '{"piece": 1}', '{"piece": "a", "state": "done"}', "[]"])
def test_any_other_line_makes_the_step_invalid(line: str) -> None:
    said: list[str] = []
    with pytest.raises(SandboxFailed, match="bad_output"):
        run(f"import json\nprint({line!r}, flush=True)\n{END}", said)
    assert said == []


def test_pieces_nobody_asked_for_are_not_accepted() -> None:
    with pytest.raises(SandboxFailed, match="bad_output"):
        run("import json\nprint(json.dumps({'piece': 'a'}))\n" + END, None)


def test_pieces_count_towards_the_output_limit() -> None:
    said: list[str] = []
    flood = "import json\nfor _ in range(200): print(json.dumps({'piece': 'x' * 20}), flush=True)\n"
    with pytest.raises(SandboxFailed, match="output_too_large"):
        run(flood + END, said)
    assert sum(map(len, said)) <= 1000


class SlowModel(BaseHTTPRequestHandler):
    wait = threading.Event()

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.end_headers()
        for content in ("first", " second"):
            self.wfile.write(json.dumps({"message": {"content": content}}).encode() + b"\n")
            self.wfile.flush()
            self.wait.wait(20)
        self.wfile.write(json.dumps({"done": True, "eval_count": 2}).encode() + b"\n")

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def slow_model() -> Iterator[None]:
    SlowModel.wait.clear()
    try:
        server = ThreadingHTTPServer(("127.0.0.1", 11435), SlowModel)
    except OSError:
        pytest.skip("MCP-PEL's own Ollama is running on its port")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield
    SlowModel.wait.set()
    server.shutdown()
    server.server_close()


@pytest.mark.skipif(
    platform.machine() != "aarch64" or platform.system() != "Linux" or landlock_abi() < 6,
    reason="confinement is implemented for Linux aarch64 with Landlock ABI >= 6",
)
def test_the_real_confined_step_hands_on_words_before_it_ends(
    tmp_path: Path, slow_model: None
) -> None:
    key = Ed25519PrivateKey.generate()
    said: list[str] = []
    done: list[RunResult] = []

    def work() -> None:
        with live.listening(said.append):
            done.append(
                step(tmp_path, key).execute("ollama.chat", chat(), signed(key, "generate_text"))
            )

    thread = threading.Thread(target=work)
    thread.start()
    deadline = time.monotonic() + 20
    while not said and time.monotonic() < deadline:
        time.sleep(0.02)
    assert said == ["first"]
    assert done == []  # the model is still writing
    SlowModel.wait.set()
    thread.join(20)
    assert said == ["first", " second"]
    assert done[0].output["text"] == "first second"


def test_ollama_sends_nothing_when_nobody_listens() -> None:
    lines = [{"message": {"content": "hi"}}, {"done": True}]
    transport = httpx2.MockTransport(
        lambda _: httpx2.Response(200, content="\n".join(map(json.dumps, lines)).encode())
    )
    adapter = OllamaAdapter(transport=transport, profile=Path("/bin/true"))
    assert adapter.execute("ollama.chat", chat(), GRANT).output["text"] == "hi"


# --- the chat ------------------------------------------------------------------------------------


@pytest.fixture
def ctx(context_fields: dict[str, Any]) -> TrustedContext:
    return TrustedContext(**context_fields)


def asked(ctx: TrustedContext, mode: Any, *, watch: bool) -> tuple[ConversationManager, Any, str]:
    gateway = FakeGateway()
    manager = ConversationManager(MemoryConversations(), gateway, watch_on=watch)
    convo = manager.store.create_conversation(manager.owner(ctx), "x", None)
    assert convo is not None
    sent = manager.send(ctx, convo.id, "hello", mode, "quality", (), None)
    return manager, gateway, sent["answer"]["id"]


def test_the_chat_shows_a_written_answer_as_it_grows(ctx: TrustedContext) -> None:
    manager, gateway, mid = asked(ctx, "text", watch=True)
    assert "partial" not in manager.answer(ctx, mid)
    gateway.writing = "Once upon"
    shown = manager.answer(ctx, mid)
    assert (shown["state"], shown["partial"]) == ("running", "Once upon")
    gateway.finish(next(iter(gateway.jobs)), {"text": "Once upon a time"})
    shown = manager.answer(ctx, mid)
    assert shown["result"]["text"] == "Once upon a time"
    assert "partial" not in shown


def test_a_planned_answer_is_never_shown_before_its_release(ctx: TrustedContext) -> None:
    manager, gateway, mid = asked(ctx, "auto", watch=True)
    gateway.writing = "The average salary is"
    assert "partial" not in manager.answer(ctx, mid)
    assert gateway.watched == []  # not even asked for


def test_an_application_or_a_switched_off_chat_gets_finished_answers_only(
    ctx: TrustedContext,
) -> None:
    manager, gateway, mid = asked(ctx, "text", watch=False)
    gateway.writing = "Once upon"
    assert "partial" not in manager.answer(ctx, mid)
    assert ConversationManager(manager.store, gateway).watch_on is False


def test_a_withdrawn_permission_takes_the_words_away(ctx: TrustedContext) -> None:
    manager, gateway, mid = asked(ctx, "text", watch=True)
    gateway.writing = PelError(ErrorCode.POLICY_DENIED, ReasonCode.GRANT_NO_LONGER_VALID)
    shown = manager.answer(ctx, mid)
    assert shown["state"] == "unavailable"
    assert "partial" not in shown
