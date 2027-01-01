"""The workspace's conversation API (W2, ADR-0036): ``/workspace/api/v1/...`` routes.

Every route is behind the workspace's sign-in guard (session → registry identity → Cedar
``use_workspace``; writes also need the session's CSRF token and an allowed Origin) and its
per-session request budget. Each touches only the signed-in person's own rows; anything that runs
or shows a result goes through ``ConversationManager`` and so through the gateway's one call path.
Audit events name the action only, never a title, a message or an answer.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal

import anyio
from pydantic import AfterValidator, Field, StringConstraints, ValidationError
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import BaseRoute, Route

from pel_core.policy import CedarPolicyEngine
from pel_core.schemas import Contract, ReasonCode, TrustedContext
from pel_core.web.body import has_nul, read_limited
from pel_core.web.signin import error, json_response
from pel_core.workspace.conversations import ConversationStore, Full, Mode
from pel_core.workspace.manager import ConversationManager, Refused, message_view
from pel_core.workspace.preferences import PreferenceStore

CONVERSATIONS_ACTION = "workspace_conversations"
MEMORY_ACTION = "workspace_memory"
SHOWN_MESSAGES = 60
"""The newest messages a conversation view carries; older ones come with ``before``."""
MAX_BODY = 12_000
RECEIPT = re.compile(r"rcpt-[0-9a-f]{32}")


def _no_nul(value: str) -> str:
    if "\x00" in value:  # PostgreSQL text can never hold it (W6)
        raise ValueError("nul")
    return value


def _plain_json(value: dict[str, Any]) -> dict[str, Any]:
    if has_nul(value):  # the row keeps these inputs, and jsonb can never hold it
        raise ValueError("nul")
    return value


Plain = AfterValidator(_no_nul)
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80), Plain]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120), Plain
]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")]


class NewConversation(Contract):
    title: Title = "New conversation"
    project_id: str | None = None


class ConversationChange(Contract):
    title: Title | None = None
    project_id: str | None = None
    clear_project: bool = False


class NewMessage(Contract):
    body: Annotated[str, StringConstraints(min_length=1, max_length=8000), Plain]
    mode: Mode = "auto"
    preference: Literal["quality", "speed"] | None = None
    client_key: Key | None = None


class Retry(Contract):
    preference: Literal["quality", "speed"] | None = None


class PreviewRequest(Contract):
    body: Annotated[str, StringConstraints(max_length=8000), Plain] = ""
    mode: Mode = "auto"
    preference: Literal["quality", "speed"] | None = None


class Run(Contract):
    """One tool run (ADR-0060). ``confirmed`` is the person's own click on Run."""

    tool: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")]
    arguments: Annotated[dict[str, Any], AfterValidator(_plain_json)] = Field(default_factory=dict)
    confirmed: bool = False
    client_key: Key | None = None


class NewProject(Contract):
    name: Name


class NewMemory(Contract):
    body: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300), Plain
    ]


Guard = Callable[[Callable[..., Any]], Callable[[Request], Awaitable[Response]]]
Record = Callable[[TrustedContext, str, Literal["allowed", "denied"], ReasonCode | None], None]


async def _body[C: Contract](request: Request, model: type[C]) -> C | Response:
    raw = await read_limited(request, MAX_BODY)
    if raw is None:
        return error("too_large", 413)
    try:
        return model.model_validate_json(raw or b"{}")
    except ValidationError:
        return error("invalid", 422)


def _refused(e: Refused) -> Response:
    if e.review_id is not None:  # which approval request to wait for
        return json_response({"error": e.code, "review_id": e.review_id}, status=e.status)
    return error(e.code, e.status)


@dataclass
class ChatApi:
    manager: ConversationManager
    store: ConversationStore
    policy: CedarPolicyEngine
    preferences: PreferenceStore
    record: Record

    def _memory_on(self, ctx: TrustedContext) -> list[str]:
        """The person's saved notes, if they turned memory on and policy permits it now."""
        if not self.memory_allowed(ctx):
            return []
        if not self.preferences.get(ctx.tenant_id, ctx.user_id).memory_enabled:
            return []
        return [m.body for m in self.store.memory(self.manager.owner(ctx))]

    def memory_allowed(self, ctx: TrustedContext) -> bool:
        return self.manager.memory_permitted(
            ctx, self.policy.allow_execution(ctx, MEMORY_ACTION).allowed
        )

    def _preference(self, ctx: TrustedContext, chosen: str | None) -> str:
        return chosen or self.preferences.get(ctx.tenant_id, ctx.user_id).text_preference

    def client_key(self, request: Request, given: str | None) -> str | None:
        """The key that names one send, so a repeat after a lost reply starts nothing new."""
        return given

    def _run(self, fn: Callable[[], Response]) -> Awaitable[Response]:
        return anyio.to_thread.run_sync(fn)

    # --- conversations -------------------------------------------------------------------------

    def list_conversations(self, request: Request, ctx: TrustedContext) -> Response:
        self.manager.purge_old(ctx)
        owner = self.manager.owner(ctx)
        q = request.query_params.get("q", "").strip()[:80] or None
        project = request.query_params.get("project") or None
        found = self.store.conversations(owner, project_id=project, search=q)
        return json_response({
            "conversations": [
                {"id": c.id, "title": c.title, "project_id": c.project_id,
                 "updated_at": c.updated_at.isoformat()} for c in found],
            "projects": [{"id": p.id, "name": p.name} for p in self.store.projects(owner)],
            "modes": self.manager.modes(ctx),
            "memory_allowed": self.memory_allowed(ctx),
            "retention_days": self.manager.retention_days,
        })  # fmt: skip

    async def create_conversation(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, NewConversation)
        if isinstance(parsed, Response):
            return parsed

        def create() -> Response:
            if not self.manager.modes(ctx):
                return error("not_permitted", 403)
            try:
                made = self.store.create_conversation(
                    self.manager.owner(ctx), parsed.title, parsed.project_id
                )
            except Full:
                return error("too_many", 409)
            if made is None:
                return error("not_found", 404)
            self.record(ctx, CONVERSATIONS_ACTION, "allowed", None)
            return json_response({"id": made.id, "title": made.title,
                                  "project_id": made.project_id}, status=201)  # fmt: skip

        return await self._run(create)

    def show_conversation(self, request: Request, ctx: TrustedContext) -> Response:
        owner = self.manager.owner(ctx)
        found = self.store.conversation(owner, request.path_params["cid"])
        if found is None:
            return error("not_found", 404)
        messages = self.store.messages(owner, found.id)
        try:
            before = int(request.query_params.get("before", "0")) or None
        except ValueError:
            return error("invalid", 422)
        if before is not None:
            messages = [m for m in messages if m.seq < before]
        earlier = max(0, len(messages) - SHOWN_MESSAGES)
        shown = []
        for m in messages[earlier:]:
            shown.append(
                self.manager.answer(ctx, m.id) if m.role == "assistant" else message_view(m)
            )
        return json_response({
            "id": found.id, "title": found.title, "project_id": found.project_id,
            "messages": shown, "earlier": earlier,
        })  # fmt: skip

    async def change_conversation(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, ConversationChange)
        if isinstance(parsed, Response):
            return parsed

        def change() -> Response:
            done = self.store.update_conversation(
                self.manager.owner(ctx), request.path_params["cid"], title=parsed.title,
                project_id=parsed.project_id, clear_project=parsed.clear_project,
            )  # fmt: skip
            self.record(ctx, CONVERSATIONS_ACTION, "allowed" if done else "denied",
                        None if done else ReasonCode.INVALID_INPUT)  # fmt: skip
            return json_response({"changed": True}) if done else error("not_found", 404)

        return await self._run(change)

    def delete_conversation(self, request: Request, ctx: TrustedContext) -> Response:
        done = self.store.delete_conversation(self.manager.owner(ctx), request.path_params["cid"])
        self.record(ctx, CONVERSATIONS_ACTION, "allowed" if done else "denied",
                    None if done else ReasonCode.INVALID_INPUT)  # fmt: skip
        return json_response({"deleted": True}) if done else error("not_found", 404)

    # --- messages and answers ------------------------------------------------------------------

    async def send(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, NewMessage)
        if isinstance(parsed, Response):
            return parsed

        def send() -> Response:
            try:
                sent = self.manager.send(
                    ctx, request.path_params["cid"], parsed.body, parsed.mode,
                    self._preference(ctx, parsed.preference),
                    self._memory_on(ctx) if parsed.mode == "text" else [],
                    self.client_key(request, parsed.client_key),
                )  # fmt: skip
            except Refused as e:
                return _refused(e)
            return json_response(sent, status=201)

        return await self._run(send)

    async def use_tool(self, request: Request, ctx: TrustedContext) -> Response:
        """A tool the person picked from the menu, in this conversation."""
        parsed = await _body(request, Run)
        if isinstance(parsed, Response):
            return parsed

        def use() -> Response:
            try:
                return json_response(self.manager.use(
                    ctx, request.path_params["cid"], parsed.tool, parsed.arguments,
                    parsed.confirmed, parsed.client_key, self._preference(ctx, None),
                ), status=201)  # fmt: skip
            except Refused as e:
                return _refused(e)

        return await self._run(use)

    async def run_proposal(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, Run)
        if isinstance(parsed, Response):
            return parsed

        def run() -> Response:
            try:
                return json_response(self.manager.run(
                    ctx, request.path_params["mid"], parsed.tool, parsed.arguments,
                    parsed.confirmed, self._preference(ctx, None), self._memory_on(ctx),
                ), status=201)  # fmt: skip
            except Refused as e:
                return _refused(e)

        return await self._run(run)

    def answer(self, request: Request, ctx: TrustedContext) -> Response:
        try:
            return json_response(self.manager.answer(ctx, request.path_params["mid"]))
        except Refused as e:
            return _refused(e)

    def cancel(self, request: Request, ctx: TrustedContext) -> Response:
        try:
            return json_response(self.manager.cancel(ctx, request.path_params["mid"]))
        except Refused as e:
            return _refused(e)

    async def retry(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, Retry)
        if isinstance(parsed, Response):
            return parsed

        def retry() -> Response:
            mid = request.path_params["mid"]
            found = self.store.message(self.manager.owner(ctx), mid)
            mode = found.mode if found is not None else "auto"
            try:
                again = self.manager.retry(
                    ctx, mid, self._preference(ctx, parsed.preference),
                    self._memory_on(ctx) if mode == "text" else [],
                )  # fmt: skip
            except Refused as e:
                return _refused(e)
            return json_response(again, status=201)

        return await self._run(retry)

    async def preview(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, PreviewRequest)
        if isinstance(parsed, Response):
            return parsed

        def preview() -> Response:
            try:
                chosen = self._preference(ctx, parsed.preference)
                return json_response(self.manager.preview(ctx, parsed.mode, parsed.body, chosen))
            except Refused as e:
                return _refused(e)

        return await self._run(preview)

    def verify_receipt(self, request: Request, ctx: TrustedContext) -> Response:
        receipt = request.path_params["rid"]
        if not RECEIPT.fullmatch(receipt):
            return error("not_found", 404)
        try:
            return json_response(self.manager.verify_receipt(ctx, receipt))
        except Refused as e:
            return _refused(e)

    # --- projects ------------------------------------------------------------------------------

    def list_projects(self, request: Request, ctx: TrustedContext) -> Response:
        owner = self.manager.owner(ctx)
        return json_response({"projects": [{"id": p.id, "name": p.name}
                                           for p in self.store.projects(owner)]})  # fmt: skip

    async def create_project(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, NewProject)
        if isinstance(parsed, Response):
            return parsed

        def create() -> Response:
            try:
                made = self.store.create_project(self.manager.owner(ctx), parsed.name)
            except Full:
                return error("too_many", 409)
            self.record(ctx, CONVERSATIONS_ACTION, "allowed", None)
            return json_response({"id": made.id, "name": made.name}, status=201)

        return await self._run(create)

    async def rename_project(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, NewProject)
        if isinstance(parsed, Response):
            return parsed

        def rename() -> Response:
            done = self.store.rename_project(
                self.manager.owner(ctx), request.path_params["pid"], parsed.name
            )
            return json_response({"changed": True}) if done else error("not_found", 404)

        return await self._run(rename)

    def delete_project(self, request: Request, ctx: TrustedContext) -> Response:
        done = self.store.delete_project(self.manager.owner(ctx), request.path_params["pid"])
        self.record(ctx, CONVERSATIONS_ACTION, "allowed" if done else "denied",
                    None if done else ReasonCode.INVALID_INPUT)  # fmt: skip
        return json_response({"deleted": True}) if done else error("not_found", 404)

    # --- memory --------------------------------------------------------------------------------

    def list_memory(self, request: Request, ctx: TrustedContext) -> Response:
        if not self.memory_allowed(ctx):
            return error("not_permitted", 403)
        items = self.store.memory(self.manager.owner(ctx))
        enabled = self.preferences.get(ctx.tenant_id, ctx.user_id).memory_enabled
        return json_response({"enabled": enabled, "items": [
            {"id": i.id, "body": i.body, "created_at": i.created_at.isoformat()}
            for i in items]})  # fmt: skip

    async def add_memory(self, request: Request, ctx: TrustedContext) -> Response:
        parsed = await _body(request, NewMemory)
        if isinstance(parsed, Response):
            return parsed

        def add() -> Response:
            if not self.memory_allowed(ctx):
                self.record(ctx, MEMORY_ACTION, "denied", ReasonCode.NO_MATCHING_POLICY)
                return error("not_permitted", 403)
            try:
                made = self.store.add_memory(self.manager.owner(ctx), parsed.body)
            except Full:
                return error("too_many", 409)
            self.record(ctx, MEMORY_ACTION, "allowed", None)
            return json_response({"id": made.id, "body": made.body}, status=201)

        return await self._run(add)

    def delete_memory(self, request: Request, ctx: TrustedContext) -> Response:
        done = self.store.delete_memory(self.manager.owner(ctx), request.path_params["iid"])
        self.record(ctx, MEMORY_ACTION, "allowed" if done else "denied",
                    None if done else ReasonCode.INVALID_INPUT)  # fmt: skip
        return json_response({"deleted": True}) if done else error("not_found", 404)

    # --- routes --------------------------------------------------------------------------------

    def routes(
        self, api: str, read: Guard, write: Guard,
        limited: Callable[[Callable[[Request], Awaitable[Response]]],
                          Callable[[Request], Awaitable[Response]]],
    ) -> list[BaseRoute]:  # fmt: skip
        def r(path: str, handler: Callable[..., Any], method: str = "GET") -> Route:
            guard = read if method == "GET" else write
            return Route(f"{api}/{path}", limited(guard(handler)), methods=[method])

        return [
            r("conversations", self.list_conversations),
            r("conversations", self.create_conversation, "POST"),
            r("conversations/{cid:str}", self.show_conversation),
            r("conversations/{cid:str}", self.change_conversation, "PATCH"),
            r("conversations/{cid:str}", self.delete_conversation, "DELETE"),
            r("conversations/{cid:str}/messages", self.send, "POST"),
            r("conversations/{cid:str}/tools", self.use_tool, "POST"),
            r("answers/{mid:str}", self.answer),
            r("answers/{mid:str}/run", self.run_proposal, "POST"),
            r("answers/{mid:str}/cancel", self.cancel, "POST"),
            r("messages/{mid:str}/retry", self.retry, "POST"),
            r("preview", self.preview, "POST"),
            r("receipts/{rid:str}/verify", self.verify_receipt, "POST"),
            r("projects", self.list_projects),
            r("projects", self.create_project, "POST"),
            r("projects/{pid:str}", self.rename_project, "PATCH"),
            r("projects/{pid:str}", self.delete_project, "DELETE"),
            r("memory", self.list_memory),
            r("memory", self.add_memory, "POST"),
            r("memory/{iid:str}", self.delete_memory, "DELETE"),
        ]
