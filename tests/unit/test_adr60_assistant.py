"""Tools in the chat (ADR-0060): what the model suggests is untrusted input, a tool that changes
something runs only after the person's own click, one proposal runs once, and every run is an
ordinary gateway call."""

from __future__ import annotations

import json
from typing import Any

import pytest

from pel_core.catalog import all_groups
from pel_core.errors import PelError
from pel_core.jobs.analysis import read_text
from pel_core.jobs.worker import HandlerFailed
from pel_core.schemas import CapabilityDefinition, ErrorCode, ReasonCode, TrustedContext
from pel_core.workspace import assistant as a
from pel_core.workspace.conversations import MemoryConversations, Owner
from pel_core.workspace.manager import ConversationManager, Refused

CAPS = {c.name: c for _, _, defined in all_groups()[0] for c in defined}
ART, DOC, DOC2 = "art-" + "a1" * 16, "doc-" + "b2" * 16, "doc-" + "c3" * 16
JOB = "job-" + "d4" * 16
ITEMS = [
    a.Item(ART, "report.pdf"),
    a.Item(DOC, "12 passages"),
    a.Item(DOC2, "3 passages"),
    a.Item("col-" + "e5" * 16, "Travel rules"),
    a.Item(JOB, "generate_image, running"),
]
REFS = a.references(ITEMS)


def choice(tool: str, **arguments: str) -> str:
    pairs = [{"name": k.replace("__", "."), "value": v} for k, v in arguments.items()]
    return json.dumps({"tool": tool, "arguments": pairs})


def read(said: str | None, allowed: list[str] | None = None) -> a.Proposal:
    visible = [CAPS[n] for n in allowed] if allowed is not None else list(CAPS.values())
    return a.read_choice(said, visible, REFS, ITEMS)


# --- reading the model's answer ----------------------------------------------------------------


@pytest.mark.parametrize("said", [
    None, "", "not json", "[]", '{"tool": "list_documents"}', '{"tool": 7, "arguments": []}',
    choice("drop_all_tables"), choice("pel_core.cli"), '{"tool":"talk","arguments":[],"x":1}',
])  # fmt: skip
def test_an_unreadable_or_unknown_choice_is_an_ordinary_answer(said: str | None) -> None:
    made = read(said)
    assert (made.tool, made.arguments, made.runs_directly) == (a.TALK, {}, True)


def test_a_tool_the_person_may_not_use_is_never_proposed() -> None:
    said = choice("compute_privately", operation="count", department="sales")
    assert read(said).tool == "compute_privately"
    assert read(said, ["list_documents"]).tool == a.TALK


def test_values_are_read_by_the_tools_own_schema() -> None:
    made = read(choice("compute_privately", operation="Calculate Average",
                       parameters__department="Engineering"))  # fmt: skip
    assert made.arguments == {
        "operation": "calculate_average",
        "resource": "finance_db",
        "parameters": {"field": "salary_usd", "department": "engineering"},
    }
    assert made.missing == ()
    assert made.runs_directly
    short = read(choice("compute_privately", operation="count", department="hr; drop table"))
    assert short.missing == ("parameters.department",)
    assert not short.runs_directly
    picture = read(choice("generate_image", prompt="a boat", width="512", steps="9999", seed="x"))
    assert picture.arguments == {"prompt": "a boat", "width": 512}


def test_the_models_own_deliberation_is_never_an_input() -> None:
    """Seen with the real Qwen4 on 2027-01-01: its thinking ended up inside a value."""
    leaked = "}]}</think>Wait, let me reconsider. The person is asking"
    read = a.propose(CAPS["create_collection"], [("name", leaked)], {}, [])
    assert read.arguments == {}
    assert read.missing == ("name",)


def test_a_long_list_of_choices_says_that_it_was_cut() -> None:
    """Seen with the real Qwen4: it took the nearest listed tool, because nothing said "more"."""
    words = a.signature(CAPS["estimate_job_resources"]).split("(", 1)[1].split(")", 1)[0]
    *names, last = words.removeprefix("tool=").split("|")
    assert last == "others like these"
    assert set(names) <= set(CAPS)


def test_ids_come_only_from_the_persons_own_list() -> None:
    def document(said: str) -> Any:
        return read(choice("summarize_documents", document_ids=said)).arguments.get("document_ids")

    refs = {item: ref for ref, item in REFS.items()}
    assert document(f"{refs[DOC]}, {refs[DOC2].lower()}") == [DOC, DOC2]
    assert document(DOC) == [DOC]
    assert document("doc-" + "0" * 32) is None  # well formed, but not theirs
    assert document(refs[ART]) is None  # the wrong kind of thing
    assert read(choice("analyze_document", artifact_id="report")).arguments == {"artifact_id": ART}
    assert read(choice("delete_document", document_id="passages")).missing == ("document_id",)
    invented = read(choice("cancel_job", job_id="job-" + "9" * 32))
    assert invented.missing == ("job_id",)


def test_two_things_with_the_same_short_reference_have_none() -> None:
    twins = [a.Item("doc-" + "ab" * 16, "x"), a.Item("doc-" + "ab" * 8 + "cd" * 8, "y")]
    assert a.references(twins) == {}


def test_only_reading_and_private_results_run_without_a_click() -> None:
    for name, cap in CAPS.items():
        if cap.destructive or cap.side_effect.value == "external_effect":
            assert not a.runs_directly(cap), name
    waits = {n for n, c in CAPS.items() if not a.runs_directly(c)}
    assert {
        "delete_artifact", "delete_document", "delete_collection", "delete_knowledge_graph",
        "index_document", "cancel_job", "run_agent", "run_workflow", "schedule_task",
        "apply_code_change", "invoke_private_api", "send_agent_notification",
        "execute_browser_task", "generate_video", "start_vision_session", "request_access",
    } <= waits  # fmt: skip
    new = CAPS["delete_document"].model_copy(update={"name": "a_new_write", "destructive": False})
    assert not a.runs_directly(new)  # a tool added later waits until it is reviewed


def test_every_tool_fits_in_one_question_with_a_full_list_of_things() -> None:
    many = [a.Item(f"doc-{i:05x}{'0' * 27}", "passages " * 12) for i in range(a.MAX_ITEMS)]
    said = "Zusammenfassung " * 125
    prompt = a.choice_prompt(CAPS.values(), many, a.references(many), ["x" * 2000] * 9, said)
    assert len(prompt) <= a.PROMPT_LIMIT
    assert prompt.endswith(said)
    for cap in a.suggestable(CAPS.values()):
        assert f"- {cap.name}(" in prompt, cap.name


# --- the manager -------------------------------------------------------------------------------


class Gateway:
    """Stands in for ``GatewayService`` with the real tool definitions."""

    def __init__(self) -> None:
        self.allowed = set(CAPS)
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.chooses = choice("talk")
        self.refuse: PelError | None = None
        self.jobs: dict[str, tuple[str, dict[str, Any]]] = {}

    def visible_capabilities(self, ctx: TrustedContext | None) -> tuple[CapabilityDefinition, ...]:
        return tuple(c for n, c in CAPS.items() if n in self.allowed)

    def permits(self, ctx: TrustedContext, name: str) -> bool | None:
        return name in self.allowed

    def live_text(self, ctx: TrustedContext, job_id: str) -> str | None:
        return None

    def made(self, name: str) -> list[dict[str, Any]]:
        return [args for n, args in self.calls if n == name]

    def call(self, ctx: TrustedContext | None, name: object, arguments: Any) -> dict[str, Any]:
        tool = str(name)
        self.calls.append((tool, dict(arguments)))
        if tool not in self.allowed:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        lists = {"list_artifacts": "artifacts", "list_documents": "documents",
                 "list_collections": "collections", "list_my_jobs": "jobs",
                 "list_schedules": "schedules"}  # fmt: skip
        if tool == "list_documents":
            return {"documents": [{"document_id": DOC, "label": "L1", "owned": True, "chunks": 4,
                                   "shared_roles": []}]}  # fmt: skip
        if tool in lists:
            return {lists[tool]: []}
        if tool == "get_job_status":
            return {"job_id": arguments["job_id"], "state": "succeeded", "attempts": 1}
        if tool == "get_job_result":
            return {"job_id": arguments["job_id"], "state": "succeeded",
                    "result": self.jobs[arguments["job_id"]][1]}  # fmt: skip
        if self.refuse is not None:
            raise self.refuse
        answers: Any = CAPS[tool].output_schema.get("properties", {})
        if "job_id" in answers:
            job = f"job-{len(self.jobs):032x}"
            result = ({"valid": True, "output_json": self.chooses}
                      if tool == a.CHOOSER else {"text": f"{tool} did it"})  # fmt: skip
            self.jobs[job] = (tool, result)
            return {"job_id": job, "state": "queued", "attempts": 0}
        return {"ok": tool}


@pytest.fixture
def ctx(context_fields: dict[str, Any]) -> TrustedContext:
    return TrustedContext(**context_fields)


@pytest.fixture
def gateway() -> Gateway:
    return Gateway()


@pytest.fixture
def manager(gateway: Gateway) -> ConversationManager:
    return ConversationManager(MemoryConversations(), gateway, assistant_on=True)


def start(manager: ConversationManager, ctx: TrustedContext) -> str:
    made = manager.store.create_conversation(manager.owner(ctx), "t", None)
    assert made is not None
    return made.id


def suggest(manager: ConversationManager, ctx: TrustedContext, cid: str, said: str) -> Any:
    sent = manager.send(ctx, cid, said, "assistant", "quality", (), None)
    return manager.answer(ctx, sent["answer"]["id"])


def run(
    manager: ConversationManager, ctx: TrustedContext, mid: str, tool: str,
    arguments: dict[str, Any], confirmed: bool = False,
) -> Any:  # fmt: skip
    return manager.run(ctx, mid, tool, arguments, confirmed, "quality", ())["answer"]


def test_the_mode_is_the_workspaces_and_needs_both_tools(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    assert manager.modes(ctx) == ["assistant", "auto", "text"]
    application = ConversationManager(manager.store, gateway)
    assert application.modes(ctx) == ["auto", "text"]
    cid = start(manager, ctx)
    with pytest.raises(Refused, match="not_permitted"):
        application.send(ctx, cid, "hi", "assistant", "quality", (), None)
    gateway.allowed.remove("generate_text")
    assert manager.modes(ctx) == ["auto"]
    gateway.allowed = set(CAPS) - {a.CHOOSER}
    assert manager.modes(ctx) == ["auto", "text"]


def test_a_reading_tool_runs_from_a_message_and_its_answer_is_not_stored(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    gateway.chooses = choice("list_documents")
    cid = start(manager, ctx)
    step = suggest(manager, ctx, cid, "what documents do I have?")
    assert step["step"] == "choice"
    assert step["proposal"] == {"tool": "list_documents", "arguments": {}, "missing": [],
                                "runs_directly": True}  # fmt: skip
    done = run(manager, ctx, step["id"], "list_documents", {})
    assert done["result"]["documents"][0]["document_id"] == DOC
    assert done["shown_once"]
    later = manager.answer(ctx, done["id"])
    assert later["state"] == "not_kept"
    assert "result" not in later
    assert manager.answer(ctx, step["id"]).get("superseded") is True


def test_a_change_waits_for_the_persons_click_and_runs_once(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    gateway.chooses = choice("delete_document", document_id=DOC)
    cid = start(manager, ctx)
    step = suggest(manager, ctx, cid, "delete that document")
    assert step["proposal"]["arguments"] == {"document_id": DOC}
    assert step["proposal"]["runs_directly"] is False
    with pytest.raises(Refused, match="confirmation_required"):
        run(manager, ctx, step["id"], "delete_document", {"document_id": DOC})
    assert gateway.made("delete_document") == []
    first = run(manager, ctx, step["id"], "delete_document", {"document_id": DOC}, confirmed=True)
    again = run(manager, ctx, step["id"], "delete_document", {"document_id": DOC}, confirmed=True)
    assert first["id"] == again["id"]
    assert gateway.made("delete_document") == [{"document_id": DOC}]


def test_an_ordinary_answer_uses_the_conversation(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    cid = start(manager, ctx)
    step = suggest(manager, ctx, cid, "write a poem about a boat")
    done = run(manager, ctx, step["id"], a.TALK, {})
    assert (done["tool"], done["result"]) == ("generate_text", {"text": "generate_text did it"})
    step = suggest(manager, ctx, cid, "make it shorter")
    run(manager, ctx, step["id"], a.TALK, {})
    prompt = gateway.made("generate_text")[1]["prompt"]
    assert "write a poem about a boat" in prompt
    assert "generate_text did it" in prompt  # the earlier answer, fetched again
    assert choice("talk") not in prompt  # the choosing step is no part of the conversation


def test_an_earlier_answer_never_steers_the_choice(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    cid = start(manager, ctx)
    step = suggest(manager, ctx, cid, "hello")
    run(manager, ctx, step["id"], a.TALK, {})
    suggest(manager, ctx, cid, "and now?")
    asked = gateway.made(a.CHOOSER)[1]["prompt"]
    assert "Person: hello" in asked
    assert "Used generate_text" in asked
    assert "generate_text did it" not in asked


def test_a_refused_run_leaves_nothing_behind_and_names_the_approval(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    gateway.chooses = choice("run_workflow", workflow="department_brief_v1", department="sales")
    cid = start(manager, ctx)
    step = suggest(manager, ctx, cid, "run the brief")
    before = len(manager.store.messages(manager.owner(ctx), cid))
    gateway.refuse = PelError(ErrorCode.APPROVAL_REQUIRED, ReasonCode.APPROVAL_PENDING,
                              review_id="apr-1")  # fmt: skip
    with pytest.raises(Refused) as caught:
        run(manager, ctx, step["id"], "run_workflow", step["proposal"]["arguments"], True)
    assert (caught.value.status, caught.value.review_id) == (403, "apr-1")
    assert len(manager.store.messages(manager.owner(ctx), cid)) == before
    gateway.refuse = None  # approved elsewhere: the same proposal can run now
    assert run(manager, ctx, step["id"], "run_workflow", step["proposal"]["arguments"], True)


def test_a_tool_picked_from_the_menu_needs_no_model(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    cid = start(manager, ctx)
    args = {"prompt": "a boat", "wait_seconds": 20, "idempotency_key": "mine-mine"}
    made = manager.use(ctx, cid, "generate_image", args, False, "key-123456", "quality")
    again = manager.use(ctx, cid, "generate_image", args, False, "key-123456", "quality")
    assert made["answer"]["id"] == again["answer"]["id"]
    assert made["answer"]["arguments"] == {"prompt": "a boat"}
    sent = gateway.made("generate_image")
    assert len(sent) == 1
    assert sent[0]["wait_seconds"] == 0  # never waits in a request
    assert gateway.made(a.CHOOSER) == []
    for tool, code in (("store_artifact", "not_from_chat"), ("no_such_tool", "not_permitted"),
                       ("delete_document", "confirmation_required")):  # fmt: skip
        with pytest.raises(Refused, match=code):
            manager.use(ctx, cid, tool, {}, False, None, "quality")
    gateway.refuse = PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
    before = len(manager.store.messages(manager.owner(ctx), cid))
    with pytest.raises(Refused, match="invalid_schema"):
        manager.use(ctx, cid, "generate_image", {}, False, None, "quality")
    assert len(manager.store.messages(manager.owner(ctx), cid)) == before


def test_someone_elses_step_is_not_found(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    gateway.chooses = choice("list_documents")
    cid = start(manager, ctx)
    step = suggest(manager, ctx, cid, "list my documents")
    stranger = ctx.model_copy(update={"user_id": "user-employee-1"})
    with pytest.raises(Refused, match="not_found"):
        run(manager, stranger, step["id"], "list_documents", {})
    with pytest.raises(Refused, match="not_found"):
        manager.use(stranger, cid, "list_documents", {}, False, None, "quality")
    assert manager.store.messages(Owner(ctx.tenant_id, "user-employee-1"), cid) == []


def test_a_document_made_from_an_attached_file_keeps_the_files_name(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    """Otherwise "summarise my travel policy" has only passage counts to choose from."""
    cid = start(manager, ctx)
    art = "art-" + "7" * 32
    suggest(manager, ctx, cid, f"Look at this [file: travel-policy.txt = {art}]")
    manager.use(ctx, cid, "index_document", {"artifact_id": art}, True, None, "quality")
    (job,) = [j for j, (tool, _) in gateway.jobs.items() if tool == "index_document"]
    gateway.jobs[job] = ("index_document", {"document_id": DOC})
    suggest(manager, ctx, cid, "summarise my travel policy")
    asked = gateway.made(a.CHOOSER)
    assert "4 passages" in asked[0]["prompt"]
    (ref,) = [r for r, i in a.references([a.Item(DOC, "")]).items() if i == DOC]
    (line,) = [x for x in asked[-1]["prompt"].splitlines() if ref in x]
    assert "travel-policy.txt" in line


def test_an_attached_file_reaches_the_model_by_reference_and_name(
    manager: ConversationManager, gateway: Gateway, ctx: TrustedContext
) -> None:
    """The real Qwen4, shown the raw 32-digit note, answered that it cannot open files."""
    art = "art-" + "7" * 32
    line = a.attached({"F777777": art}, art, "boat\n rules.txt")
    assert line == '[attached file F777777: "boat rules.txt"]'
    suggest(manager, ctx, start(manager, ctx), f"Read this\n[file: boat-rules.txt = {art}]")
    prompt = gateway.made(a.CHOOSER)[-1]["prompt"]
    assert prompt.endswith('Read this\n[attached file: "boat-rules.txt"]')
    assert art not in prompt


def test_a_text_file_is_read_without_a_parser_or_a_model() -> None:
    found = read_text(b"One two.\n\nThree four five.\r\n\r\n\r\nSix")
    assert found["units"] == 3
    assert found["words"] == 6
    assert not found["truncated"]
    assert read_text(b"x" * 20_001)["truncated"]
    with pytest.raises(HandlerFailed, match="control_characters"):
        read_text("hidden \u202e text".encode())
