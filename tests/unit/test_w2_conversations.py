"""W2 conversations without the stack (ADR-0036): the store keeps people apart and stores no
answer content, the manager routes every message through the gateway's one call path, follows
the gateway's decision, fetches answers again each time, and bounds the context it builds."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest

from pel_core.errors import PelError
from pel_core.schemas import CapabilityDefinition, ErrorCode, ReasonCode, TrustedContext
from pel_core.workspace.conversations import (
    MAX_MEMORY,
    Full,
    MemoryConversations,
    Owner,
)
from pel_core.workspace.manager import (
    MAX_AUTO_CHARS,
    PROMPT_LIMIT,
    ConversationManager,
    Refused,
    answer_text,
    build_prompt,
)

A = Owner("tenant-synth-a", "user-analyst-1")
B = Owner("tenant-synth-a", "user-employee-1")
OTHER_TENANT = Owner("tenant-synth-b", "user-analyst-1")


class FakeGateway:
    """Stands in for ``GatewayService``: records every call and answers like the job tools."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.permitted = {"ask", "generate_text", "get_job_status", "get_job_result",
                          "cancel_job", "preview_execution", "verify_receipt"}  # fmt: skip
        self.jobs: dict[str, dict[str, Any]] = {}
        self.withdrawn: set[str] = set()
        self.refuse_next: ErrorCode | None = None
        self.writing: str | PelError | None = None
        self.watched: list[str] = []

    def live_text(self, ctx: TrustedContext, job_id: str) -> str | None:
        self.watched.append(job_id)
        if isinstance(self.writing, PelError):
            raise self.writing
        return self.writing

    def visible_capabilities(self, ctx: TrustedContext | None) -> tuple[CapabilityDefinition, ...]:
        return ()

    def permits(self, ctx: TrustedContext, name: str) -> bool | None:
        return name in self.permitted

    def call(self, ctx: TrustedContext | None, name: object, arguments: Any) -> dict[str, Any]:
        assert ctx is not None
        self.calls.append((ctx.user_id, str(name), dict(arguments)))
        if self.refuse_next is not None:
            code, self.refuse_next = self.refuse_next, None
            raise PelError(code, ReasonCode.NO_MATCHING_POLICY)
        if name in ("ask", "generate_text"):
            key = arguments["idempotency_key"]
            made = f"job-{abs(hash((ctx.user_id, key))):032x}"
            self.jobs.setdefault(made, {"state": "running", "owner": ctx.user_id, "tool": name})
            return {"job_id": made, "state": "queued", "attempts": 0}
        found: dict[str, Any] | None = self.jobs.get(arguments.get("job_id", ""))
        job: dict[str, Any] = found or {}
        if name in ("get_job_status", "get_job_result", "cancel_job") and (
            found is None or job["owner"] != ctx.user_id
        ):
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        if name == "get_job_status":
            return {"job_id": arguments["job_id"], "state": job["state"], "attempts": 1}
        if name == "get_job_result":
            if arguments["job_id"] in self.withdrawn:
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.GRANT_NO_LONGER_VALID)
            if job["state"] != "succeeded":
                raise PelError(ErrorCode.RESOURCE_QUEUED, ReasonCode.RESULT_UNAVAILABLE)
            return {"job_id": arguments["job_id"], "state": "succeeded", "result": job["result"]}
        if name == "cancel_job":
            job["state"] = "canceled"
            return {"job_id": arguments["job_id"], "state": "canceled", "attempts": 1}
        if name == "preview_execution":
            return {"tool": arguments["tool"], "permitted": True}
        raise AssertionError(name)

    def finish(self, job_id: str, result: dict[str, Any]) -> None:
        self.jobs[job_id].update(state="succeeded", result=result)


@pytest.fixture
def ctx(context_fields: dict[str, Any]) -> TrustedContext:
    return TrustedContext(**context_fields)


@pytest.fixture
def gateway() -> FakeGateway:
    return FakeGateway()


@pytest.fixture
def store() -> MemoryConversations:
    return MemoryConversations()


@pytest.fixture
def manager(store: MemoryConversations, gateway: FakeGateway) -> ConversationManager:
    return ConversationManager(store, gateway)


def other(ctx: TrustedContext, user: str) -> TrustedContext:
    return ctx.model_copy(update={"user_id": user})


# --- the store ---------------------------------------------------------------------------------


def test_one_persons_rows_are_invisible_to_everyone_else(store: MemoryConversations) -> None:
    project = store.create_project(A, "Budget")
    convo = store.create_conversation(A, "Q3", project.id)
    assert convo is not None
    added = store.add_user_message(A, convo.id, "average salary?", "auto", None)
    assert added is not None
    note = store.add_memory(A, "I report in USD")
    for stranger in (B, OTHER_TENANT):
        assert store.conversation(stranger, convo.id) is None
        assert store.messages(stranger, convo.id) == []
        assert store.message(stranger, added[0].id) is None
        assert store.conversations(stranger) == []
        assert store.projects(stranger) == []
        assert store.memory(stranger) == []
        assert not store.update_conversation(stranger, convo.id, title="mine now")
        assert not store.delete_conversation(stranger, convo.id)
        assert not store.rename_project(stranger, project.id, "x")
        assert not store.delete_project(stranger, project.id)
        assert not store.delete_memory(stranger, note.id)
        assert store.add_user_message(stranger, convo.id, "hi", "auto", None) is None
        assert store.create_conversation(stranger, "in A's project", project.id) is None
    assert store.conversation(A, convo.id) is not None


def test_an_answer_stores_a_job_reference_and_never_content(store: MemoryConversations) -> None:
    convo = store.create_conversation(A, "t", None)
    assert convo is not None
    asked, _ = store.add_user_message(A, convo.id, "hello", "text", None) or (None, None)
    assert asked is not None
    answer = store.add_assistant_message(A, convo.id, asked.id, "job-" + "a" * 32, "ask", "auto")
    assert answer is not None
    assert answer.body is None
    assert answer.job_id == "job-" + "a" * 32
    assert store.add_assistant_message(A, convo.id, asked.id, "not-a-job", "ask", "auto") is None
    assert (
        store.add_assistant_message(A, convo.id, answer.id, "job-" + "b" * 32, "ask", "auto")
        is None
    )  # an answer must reply to a person's message


def test_search_covers_titles_and_the_persons_own_words(store: MemoryConversations) -> None:
    one = store.create_conversation(A, "Budget review", None)
    two = store.create_conversation(A, "Untitled", None)
    assert one is not None
    assert two is not None
    store.add_user_message(A, two.id, "what about 100%_ of travel?", "auto", None)
    assert [c.id for c in store.conversations(A, search="budget")] == [one.id]
    assert [c.id for c in store.conversations(A, search="100%_")] == [two.id]
    assert store.conversations(A, search="nothing like this") == []


def test_deleting_a_project_keeps_its_conversations(store: MemoryConversations) -> None:
    project = store.create_project(A, "P")
    convo = store.create_conversation(A, "c", project.id)
    assert convo is not None
    assert store.delete_project(A, project.id)
    found = store.conversation(A, convo.id)
    assert found is not None
    assert found.project_id is None


def test_caps_are_enforced(store: MemoryConversations) -> None:
    for i in range(MAX_MEMORY):
        store.add_memory(A, f"note {i}")
    with pytest.raises(Full):
        store.add_memory(A, "one too many")


def test_a_repeated_send_with_the_same_key_is_one_message(store: MemoryConversations) -> None:
    convo = store.create_conversation(A, "c", None)
    assert convo is not None
    first = store.add_user_message(A, convo.id, "hi", "auto", "key-00000001")
    again = store.add_user_message(A, convo.id, "hi", "auto", "key-00000001")
    assert first is not None
    assert again is not None
    assert first[1]
    assert not again[1]
    assert first[0].id == again[0].id
    assert len(store.messages(A, convo.id)) == 1


def test_retention_deletes_only_the_persons_old_conversations(store: MemoryConversations) -> None:
    old = store.create_conversation(A, "old", None)
    theirs = store.create_conversation(B, "theirs", None)
    assert old is not None
    assert theirs is not None
    later = old.updated_at + timedelta(days=200)
    assert store.purge(A, later - timedelta(days=180)) == 1
    assert store.conversation(A, old.id) is None
    assert store.conversation(B, theirs.id) is not None


# --- the manager -------------------------------------------------------------------------------


def test_auto_goes_to_ask_and_text_to_generate_text_with_the_persons_context(
    manager: ConversationManager, store: MemoryConversations, gateway: FakeGateway,
    ctx: TrustedContext,
) -> None:  # fmt: skip
    convo = store.create_conversation(manager.owner(ctx), "c", None)
    assert convo is not None
    sent = manager.send(ctx, convo.id, "average salary in Sales?", "auto", "quality", [], None)
    assert gateway.calls[-1][:2] == (ctx.user_id, "ask")
    assert gateway.calls[-1][2]["request"] == "average salary in Sales?"
    assert "job_id" not in sent["answer"]  # the browser names messages, never jobs
    gateway.finish(
        next(iter(gateway.jobs)), {"answer": "About 91,000.", "intent": "private_aggregate"}
    )

    manager.send(
        ctx, convo.id, "Write that as a sentence.", "text", "speed", ["I like short"], None
    )
    _, tool, arguments = gateway.calls[-1]
    assert tool == "generate_text"
    assert arguments["preference"] == "speed"
    prompt = arguments["prompt"]
    assert "average salary in Sales?" in prompt
    assert "About 91,000." in prompt
    assert "I like short" in prompt
    assert prompt.endswith("Person: Write that as a sentence.\nAssistant:")


def test_a_denial_is_the_gateways_and_nothing_is_called_when_not_permitted(
    manager: ConversationManager, store: MemoryConversations, gateway: FakeGateway,
    ctx: TrustedContext,
) -> None:  # fmt: skip
    convo = store.create_conversation(manager.owner(ctx), "c", None)
    assert convo is not None
    gateway.permitted.discard("generate_text")
    with pytest.raises(Refused) as refused:
        manager.send(ctx, convo.id, "hi", "text", "quality", [], None)
    assert refused.value.code == "not_permitted"
    assert gateway.calls == []
    assert manager.modes(ctx) == ["auto"]

    gateway.refuse_next = ErrorCode.POLICY_DENIED  # Cedar says no at call time
    with pytest.raises(Refused) as refused:
        manager.send(ctx, convo.id, "hi", "auto", "quality", [], None)
    assert (refused.value.code, refused.value.status) == ("policy_denied", 403)
    asked = store.messages(manager.owner(ctx), convo.id)
    # the first send was refused before anything was stored; the second kept the person's words
    # (so they can retry) but no answer, since the gateway made no job
    assert [m.role for m in asked] == ["user"]


def test_an_answer_is_fetched_again_each_time_and_follows_the_live_grant(
    manager: ConversationManager, store: MemoryConversations, gateway: FakeGateway,
    ctx: TrustedContext,
) -> None:  # fmt: skip
    convo = store.create_conversation(manager.owner(ctx), "c", None)
    assert convo is not None
    sent = manager.send(ctx, convo.id, "hello", "auto", "quality", [], None)
    mid = sent["answer"]["id"]
    assert manager.answer(ctx, mid)["state"] == "running"
    job = next(iter(gateway.jobs))
    gateway.finish(job, {"answer": "Hi."})
    assert manager.answer(ctx, mid)["result"] == {"answer": "Hi."}
    gateway.withdrawn.add(job)  # the grant ended, or a tool in it is no longer permitted
    shown = manager.answer(ctx, mid)
    assert shown["state"] == "unavailable"
    assert "result" not in shown
    # and a withdrawn answer is not used as context either
    manager.send(ctx, convo.id, "and then?", "text", "quality", [], None)
    assert "Hi." not in gateway.calls[-1][2]["prompt"]


def test_another_person_cannot_read_cancel_or_retry_an_answer(
    manager: ConversationManager, store: MemoryConversations, ctx: TrustedContext,
) -> None:  # fmt: skip
    convo = store.create_conversation(manager.owner(ctx), "c", None)
    assert convo is not None
    sent = manager.send(ctx, convo.id, "hello", "auto", "quality", [], None)
    stranger = other(ctx, "user-employee-1")
    actions: list[Callable[[], object]] = [
        lambda: manager.answer(stranger, sent["answer"]["id"]),
        lambda: manager.cancel(stranger, sent["answer"]["id"]),
        lambda: manager.retry(stranger, sent["message"]["id"], "quality", []),
    ]
    for action in actions:
        with pytest.raises(Refused) as refused:
            action()
        assert refused.value.code == "not_found"


def test_cancel_and_retry_make_a_new_job_only_when_the_last_one_finished(
    manager: ConversationManager, store: MemoryConversations, gateway: FakeGateway,
    ctx: TrustedContext,
) -> None:  # fmt: skip
    convo = store.create_conversation(manager.owner(ctx), "c", None)
    assert convo is not None
    sent = manager.send(ctx, convo.id, "hello", "auto", "quality", [], None)
    with pytest.raises(Refused) as refused:
        manager.retry(ctx, sent["answer"]["id"], "quality", [])
    assert refused.value.code == "still_running"
    assert manager.cancel(ctx, sent["answer"]["id"])["state"] == "canceled"
    again = manager.retry(ctx, sent["answer"]["id"], "quality", [])
    assert again["answer"]["id"] != sent["answer"]["id"]
    keys = [c[2]["idempotency_key"] for c in gateway.calls if c[1] == "ask"]
    assert len(set(keys)) == 2
    assert len(gateway.jobs) == 2


def test_a_lost_reply_resent_with_its_key_does_not_start_a_second_job(
    manager: ConversationManager, store: MemoryConversations, gateway: FakeGateway,
    ctx: TrustedContext,
) -> None:  # fmt: skip
    convo = store.create_conversation(manager.owner(ctx), "c", None)
    assert convo is not None
    first = manager.send(ctx, convo.id, "hello", "auto", "quality", [], "browser-key-1")
    again = manager.send(ctx, convo.id, "hello", "auto", "quality", [], "browser-key-1")
    assert again["answer"]["id"] == first["answer"]["id"]
    assert sum(1 for c in gateway.calls if c[1] == "ask") == 1


def test_message_length_follows_the_tool(
    manager: ConversationManager, store: MemoryConversations, ctx: TrustedContext
) -> None:
    convo = store.create_conversation(manager.owner(ctx), "c", None)
    assert convo is not None
    with pytest.raises(Refused):
        manager.send(ctx, convo.id, "x" * (MAX_AUTO_CHARS + 1), "auto", "quality", [], None)
    with pytest.raises(Refused):
        manager.send(ctx, convo.id, "   ", "auto", "quality", [], None)
    manager.send(ctx, convo.id, "x" * (MAX_AUTO_CHARS + 1), "text", "quality", [], None)


# --- context ---------------------------------------------------------------------------------


def test_context_keeps_the_newest_turns_and_always_the_latest_message() -> None:
    earlier = [("user" if i % 2 == 0 else "assistant", f"turn {i} " + "w" * 1500)
               for i in range(20)]  # fmt: skip
    prompt, info = build_prompt(earlier, ["note"], "the latest " + "q" * 7000)
    assert len(prompt) <= PROMPT_LIMIT
    assert info.turns_included + info.turns_left_out == 20
    assert info.turns_left_out > 0
    assert "turn 19" in prompt
    assert "turn 0 " not in prompt
    assert prompt.endswith("Assistant:")
    assert "the latest" in prompt


def test_too_many_notes_are_dropped_before_the_message() -> None:
    prompt, info = build_prompt([], ["n" * 300] * 60, "keep me")
    assert "keep me" in prompt
    assert info.memory_items == 0
    assert len(prompt) <= PROMPT_LIMIT


def test_answer_text_reads_only_released_text_fields() -> None:
    assert answer_text({"text": "plain"}) == "plain"
    both = {"answer": "A", "results": [{"capability": "generate_text", "output": {"text": "B"}}]}
    assert answer_text(both) == "A\n\nB"
    assert answer_text({"answer": None, "releases": [{"value": 1}]}) is None
