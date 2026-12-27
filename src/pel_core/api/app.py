"""The private application API (AP2, ADR-0045): ``/api/v1`` for owner-registered applications.

A third front door on the gateway's one authorization path, beside MCP and the workspace. Each
request carries a person's bearer token issued to an application (Keycloak, PKCE, scope
``pel-api``, audience ``<public URL>/api``); the registry turns it into a ``TrustedContext`` with
the application's scope ceiling (AP1). Every answer comes from ``GatewayService``: discovery from
``visible_capabilities`` and every action from ``call``, so Cedar, effect permits, the release
guard, the ledger, receipts, audit and output schemas apply exactly as for MCP, and the scope
ceiling is checked there too. The payloads are the tools' own released outputs.

JSON only, bearer only (no cookies, so no CSRF), no CORS, ``no-store``. Bodies are bounded before
they are read; JSON the parser cannot follow is invalid; NUL is refused; a budget per token; the
app fails closed itself. Private file contents never pass here: they open in the managed viewer.
"""

from __future__ import annotations

import base64
import hashlib
import inspect
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

import anyio
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Route

from pel_core.audit.log import AuditEvent, AuditSink, new_event_id
from pel_core.clock import Clock, utc_now
from pel_core.errors import PelError
from pel_core.identity.tokens import VerifiedToken
from pel_core.schemas import (
    CapabilityDefinition,
    ErrorCode,
    ReasonCode,
    SideEffectClass,
    TrustedContext,
)
from pel_core.web.body import INVALID, has_nul, load_json, read_limited
from pel_core.web.failclosed import FailClosed
from pel_core.web.signin import SECURITY_HEADERS
from pel_core.workspace.app import RateLimit
from pel_core.workspace.chat import CONVERSATIONS_ACTION, ChatApi

API_VERSION = "1"
BODY_BYTES = 6_200_000
"""A stored file's base64 (``store_artifact``'s own limit) plus its JSON."""
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
HEADERS = {**SECURITY_HEADERS, "PEL-API-Version": API_VERSION}
STATUS = {
    ErrorCode.UNAUTHORIZED: 401, ErrorCode.POLICY_DENIED: 403, ErrorCode.RELEASE_DENIED: 403,
    ErrorCode.APPROVAL_REQUIRED: 403, ErrorCode.INVALID_SCHEMA: 422, ErrorCode.RESULT_EXPIRED: 410,
    ErrorCode.RESOURCE_QUEUED: 409, ErrorCode.CANCELED: 409, ErrorCode.TIMEOUT: 409,
    ErrorCode.QUOTA_EXCEEDED: 409,
}  # fmt: skip
"""Refusals keep their code; everything else (not installed, unhealthy, internal) is 503."""


class Verifier(Protocol):
    def verify(self, token: str) -> VerifiedToken | None: ...


class Resolver(Protocol):
    def resolve_verified(self, token: VerifiedToken) -> TrustedContext | None: ...


class Service(Protocol):
    def visible_capabilities(
        self, ctx: TrustedContext | None
    ) -> tuple[CapabilityDefinition, ...]: ...

    def call(self, ctx: TrustedContext | None, name: object, arguments: Any) -> dict[str, Any]: ...


def answer(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers=HEADERS)


def refused(code: str, status: int) -> JSONResponse:
    response = answer({"error": code}, status)
    if status == 401:
        response.headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
    return response


Handler = Callable[[Request, TrustedContext], Awaitable[Response]]
FINISHED_NOTICE = "A job finished. Open the workspace to see it."
"""The one notification text (W5, ADR-0044): it names no job content, tool input or result."""
TERMINAL = frozenset({"succeeded", "failed", "canceled", "timed_out"})
EVENT_SOURCES = (
    ("list_my_jobs", "jobs", "job", "job_id", "state"),
    ("list_my_approvals", "approvals", "approval", "approval_id", "state"),
    ("get_access_status", "requests", "access_request", "request_id", "status"),
)
"""Where the event feed looks: the person's own lists, through the gateway, so an application
sees only events of what its scopes let it read."""


class AppChat(ChatApi):
    """The workspace's conversations for an application: the same rows and the same call path,
    but the person's saved notes never join an application's context (ADR-0045, AP3)."""

    def memory_allowed(self, ctx: TrustedContext) -> bool:
        return False


def _signature(event: dict[str, Any]) -> str:
    return f"{event['kind']}|{event['id']}|{event['state']}"


def _cursor(at: datetime, seen: list[str]) -> str:
    """The newest time returned and every event already returned at that time: the lists give
    times to the second, so a job can change twice within one (it must not be skipped)."""
    raw = json.dumps([at.isoformat(), sorted(seen)]).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _parse_cursor(token: str) -> tuple[datetime, frozenset[str]] | None:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        at, seen = json.loads(raw)
        if not isinstance(seen, list) or len(seen) > 200:
            return None
        return datetime.fromisoformat(at), frozenset(str(s) for s in seen)
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


@dataclass(frozen=True)
class ToolRoute:
    """One resource route onto one tool: which path parameters and query parameters become
    which arguments, and whether the body is taken."""

    path: str
    method: str
    tool: str | Callable[[dict[str, Any]], str]
    path_args: Mapping[str, str] = field(default_factory=dict)
    query_args: tuple[str, ...] = ()
    body: bool = False


ROUTES = (
    ToolRoute("models", "GET", "list_models"),
    ToolRoute("inference-backends", "GET", "list_inference_backends"),
    ToolRoute("artifacts", "GET", "list_artifacts"),
    ToolRoute("artifacts", "POST", "store_artifact", body=True),
    ToolRoute("artifacts/{artifact_id:str}", "DELETE", "delete_artifact",
              {"artifact_id": "artifact_id"}),
    ToolRoute("documents", "GET", "list_documents"),
    ToolRoute("jobs", "GET", "list_my_jobs", query_args=("state",)),
    ToolRoute("jobs/{job_id:str}", "GET", "get_job_status", {"job_id": "job_id"}),
    ToolRoute("jobs/{job_id:str}/result", "GET", "get_job_result", {"job_id": "job_id"}),
    ToolRoute("jobs/{job_id:str}/cancel", "POST", "cancel_job", {"job_id": "job_id"}),
    ToolRoute("graphs", "POST", "build_knowledge_graph", body=True),
    ToolRoute("graphs/query", "POST", "query_knowledge_graph", body=True),
    ToolRoute("graphs/answer", "POST", "answer_from_graph", body=True),
    ToolRoute("video-workflows", "GET", "list_video_workflows"),
    ToolRoute("video-jobs", "POST",
              lambda a: "generate_video_from_image" if "artifact_id" in a else "generate_video",
              body=True),
    ToolRoute("approvals", "GET", "list_my_approvals"),
    ToolRoute("access-requests", "GET", "get_access_status"),
    ToolRoute("access-requests", "POST", "request_access", body=True),
)  # fmt: skip
"""The resource routes of v1 (ADR-0045); ``POST tools/{name}`` reaches any other tool."""


@dataclass
class ApplicationApi:
    verifier: Verifier
    resolver: Resolver
    service: Service
    groups: Mapping[str, str] = field(default_factory=dict)
    """Tool → catalog group title, shown with each capability."""
    rate: RateLimit = field(default_factory=RateLimit)
    chat: ChatApi | None = None
    """Conversations, messages and projects (AP3): the workspace's own code and rows."""
    audit: AuditSink | None = None
    clock: Clock = utc_now
    sessions_of: Callable[[str], list[dict[str, Any]]] | None = None
    """The person's workspace browser sessions, for ``devices`` (when the workspace is on)."""

    def record(self, ctx: TrustedContext, action: str, outcome: Literal["allowed", "denied"],
               reason: ReasonCode | None = None) -> None:  # fmt: skip
        """An audit record for an action that is not a gateway call (conversation rows)."""
        if self.audit is None:
            return
        self.audit.record(AuditEvent(
            event_id=new_event_id(), at=self.clock(), action="call", outcome=outcome,
            user_id=ctx.user_id, tenant_id=ctx.tenant_id, client_id=ctx.client_id,
            session_id=ctx.session_id, capability=action,
            error_code=None if outcome == "allowed" else ErrorCode.POLICY_DENIED, reason=reason,
        ))  # fmt: skip

    # --- sign-in, budget and ingress ---------------------------------------------------------

    def _identify(self, token: str) -> TrustedContext | None:
        verified = self.verifier.verify(token)
        return None if verified is None else self.resolver.resolve_verified(verified)

    def _guarded(self, handler: Handler) -> Callable[[Request], Awaitable[Response]]:
        async def endpoint(request: Request) -> Response:
            scheme, _, token = request.headers.get("authorization", "").partition(" ")
            if scheme.lower() != "bearer" or not token or "access_token" in request.query_params:
                return refused("sign_in_required", 401)
            key = hashlib.sha256(token.encode()).hexdigest()  # budget per token, never logged
            if not self.rate.allow(key):
                return refused("rate_limited", 429)
            if has_nul(list(request.path_params.values())) or has_nul(
                list(request.query_params.values())
            ):
                return refused("invalid", 422)
            ctx = await anyio.to_thread.run_sync(self._identify, token)
            if ctx is None:
                return refused("sign_in_required", 401)
            return await handler(request, ctx)

        return endpoint

    async def _body(self, request: Request) -> dict[str, Any] | Response:
        raw = await read_limited(request, BODY_BYTES)
        if raw is None:
            return refused("too_large", 413)
        parsed = load_json(raw or b"{}")
        if parsed is INVALID or not isinstance(parsed, dict):
            return refused("invalid", 422)
        return parsed

    def _call(self, ctx: TrustedContext, name: str, arguments: dict[str, Any]) -> Response:
        try:
            return answer(self.service.call(ctx, name, arguments))
        except PelError as error:
            status = STATUS.get(error.code, 503)
            if error.review_id is not None:
                return answer({"error": error.code.value.lower(), "review_id": error.review_id},
                              status)  # fmt: skip
            return refused(error.code.value.lower(), status)

    def _with_idempotency(
        self, request: Request, ctx: TrustedContext, name: str, arguments: dict[str, Any]
    ) -> dict[str, Any] | Response:
        key = request.headers.get("idempotency-key")
        if key is None:
            return arguments
        if not IDEMPOTENCY_KEY.fullmatch(key) or "idempotency_key" in arguments:
            return refused("invalid", 422)
        definition = next(
            (d for d in self.service.visible_capabilities(ctx) if d.name == name), None
        )
        if definition is None:
            return refused("policy_denied", 403)  # as a call would say
        properties = definition.input_schema.get("properties")
        if not isinstance(properties, dict) or "idempotency_key" not in properties:
            return refused("idempotency_not_supported", 422)
        return {**arguments, "idempotency_key": key}

    # --- endpoints ---------------------------------------------------------------------------

    async def capabilities(self, request: Request, ctx: TrustedContext) -> Response:
        visible = await anyio.to_thread.run_sync(self.service.visible_capabilities, ctx)
        return answer({
            "api_version": API_VERSION,
            "tools": [{
                "name": d.name, "version": d.version, "description": d.description,
                "group": self.groups.get(d.name, "Other"),
                "kind": "read" if d.side_effect is SideEffectClass.NONE else "write",
                "input_schema": d.input_schema, "output_schema": d.output_schema,
            } for d in sorted(visible, key=lambda d: d.name)],
        })  # fmt: skip

    async def any_tool(self, request: Request, ctx: TrustedContext) -> Response:
        arguments = await self._body(request)
        if isinstance(arguments, Response):
            return arguments
        name = request.path_params["name"]
        return await anyio.to_thread.run_sync(self._run, request, ctx, name, arguments)

    def _run(
        self, request: Request, ctx: TrustedContext, name: str, arguments: dict[str, Any]
    ) -> Response:
        chosen = self._with_idempotency(request, ctx, name, arguments)
        if isinstance(chosen, Response):
            return chosen
        return self._call(ctx, name, chosen)

    def _resource(self, route: ToolRoute) -> Handler:
        async def handler(request: Request, ctx: TrustedContext) -> Response:
            extra = set(request.query_params) - set(route.query_args)
            if extra:
                return refused("invalid", 422)
            arguments: dict[str, Any] = {}
            if route.body:
                parsed = await self._body(request)
                if isinstance(parsed, Response):
                    return parsed
                arguments = parsed
            else:  # these take no body: at most "{}", read with a bound
                raw = await read_limited(request, 2)
                if raw is None or raw.strip() not in (b"", b"{}"):
                    return refused("invalid", 422)
            for param, argument in route.path_args.items():
                arguments[argument] = request.path_params[param]
            for name in route.query_args:
                if name in request.query_params:
                    arguments[name] = request.query_params[name]
            tool = route.tool if isinstance(route.tool, str) else route.tool(arguments)
            return await anyio.to_thread.run_sync(self._run, request, ctx, tool, arguments)

        return handler

    # --- conversations, events, notifications, devices (AP3) ---------------------------------

    def _scoped(self, scope: str, handler: Callable[..., Any]) -> Handler:
        """A conversation handler of the workspace, behind the app's ``conversations`` scope."""

        async def scoped(request: Request, ctx: TrustedContext) -> Response:
            if ctx.client_scopes is None or scope not in ctx.client_scopes:
                await anyio.to_thread.run_sync(
                    self.record, ctx, CONVERSATIONS_ACTION, "denied",
                    ReasonCode.OUTSIDE_CLIENT_SCOPE,
                )  # fmt: skip
                return refused("policy_denied", 403)
            if inspect.iscoroutinefunction(handler):
                response: Response = await handler(request, ctx)
            else:
                response = await anyio.to_thread.run_sync(handler, request, ctx)
            response.headers["PEL-API-Version"] = API_VERSION
            return response

        return scoped

    def _items(self, ctx: TrustedContext) -> list[tuple[datetime, dict[str, Any]]]:
        found: list[tuple[datetime, dict[str, Any]]] = []
        for tool, key, kind, id_field, state_field in EVENT_SOURCES:
            try:
                listed = self.service.call(ctx, tool, {})[key]
            except PelError:
                continue  # not visible to this app or person: no events from it
            for row in listed:
                stamp = row.get("decided_at") or row.get("updated_at") or row.get(
                    "requested_at") or row.get("created_at")  # fmt: skip
                if not isinstance(stamp, str):
                    continue
                event = {"kind": kind, "id": row[id_field], "state": row[state_field],
                         "at": stamp}  # fmt: skip
                if kind == "job":
                    event["tool"] = row["tool"]
                found.append((datetime.fromisoformat(stamp), event))
        found.sort(key=lambda pair: (pair[0], pair[1]["kind"], pair[1]["id"]))
        return found

    def _since(self, request: Request, ctx: TrustedContext,
               keep: Callable[[dict[str, Any]], bool]) -> Response:  # fmt: skip
        extra = set(request.query_params) - {"after"}
        given = request.query_params.get("after")
        after = _parse_cursor(given) if given else None
        if extra or (given and after is None):
            return refused("invalid", 422)
        chosen = []
        for at, event in self._items(ctx):
            if after is not None and (
                at < after[0] or (at == after[0] and _signature(event) in after[1])
            ):
                continue
            if keep(event):
                chosen.append((at, event))
        if not chosen:
            return answer({"items": [], "next": given or ""})
        newest = chosen[-1][0]
        seen = [_signature(e) for at, e in chosen if at == newest]
        if after is not None and after[0] == newest:
            seen += after[1]
        return answer({"items": [e for _, e in chosen], "next": _cursor(newest, seen)})

    def events(self, request: Request, ctx: TrustedContext) -> Response:
        """Changes of the person's own jobs, approvals and access requests: kinds, ids, states
        and times only, never inputs or results. Poll with the returned ``next``."""
        return self._since(request, ctx, lambda e: True)

    def notifications(self, request: Request, ctx: TrustedContext) -> Response:
        """Finished jobs, each with the one fixed notice text."""
        response = self._since(
            request, ctx, lambda e: e["kind"] == "job" and e["state"] in TERMINAL
        )
        if response.status_code != 200:
            return response
        body = json.loads(bytes(response.body))
        body["items"] = [{"kind": "job_finished", "job_id": e["id"], "text": FINISHED_NOTICE,
                          "at": e["at"]} for e in body["items"]]  # fmt: skip
        return answer(body)

    def devices(self, request: Request, ctx: TrustedContext) -> Response:
        """This application as the registry knows it, and the person's workspace sessions."""
        if ctx.client_scopes is None or "self_service:read" not in ctx.client_scopes:
            return refused("policy_denied", 403)
        return answer({
            "this_application": {"client_id": ctx.client_id, "device_id": ctx.device_id,
                                 "scopes": sorted(ctx.client_scopes)},
            "workspace_sessions": self.sessions_of(ctx.user_id) if self.sessions_of else [],
        })  # fmt: skip

    def _async(self, handler: Callable[[Request, TrustedContext], Response]) -> Handler:
        async def run(request: Request, ctx: TrustedContext) -> Response:
            return await anyio.to_thread.run_sync(handler, request, ctx)

        return run

    def _chat_routes(self, v1: str) -> list[BaseRoute]:
        if self.chat is None:
            return []
        chat, read, write = self.chat, "conversations:read", "conversations:write"
        table: list[tuple[str, str, str, Callable[..., Any]]] = [
            ("conversations", "GET", read, chat.list_conversations),
            ("conversations", "POST", write, chat.create_conversation),
            ("conversations/{cid:str}", "GET", read, chat.show_conversation),
            ("conversations/{cid:str}", "PATCH", write, chat.change_conversation),
            ("conversations/{cid:str}", "DELETE", write, chat.delete_conversation),
            ("conversations/{cid:str}/messages", "POST", write, chat.send),
            ("answers/{mid:str}", "GET", read, chat.answer),
            ("answers/{mid:str}/cancel", "POST", write, chat.cancel),
            ("messages/{mid:str}/retry", "POST", write, chat.retry),
            ("projects", "GET", read, chat.list_projects),
            ("projects", "POST", write, chat.create_project),
            ("projects/{pid:str}", "PATCH", write, chat.rename_project),
            ("projects/{pid:str}", "DELETE", write, chat.delete_project),
        ]
        return [Route(f"{v1}/{path}", self._guarded(self._scoped(scope, handler)),
                      methods=[method]) for path, method, scope, handler in table]  # fmt: skip

    def app(self, allowed_hosts: list[str]) -> Starlette:
        v1 = "/v1"
        routes: list[BaseRoute] = [
            Route(f"{v1}/capabilities", self._guarded(self.capabilities)),
            Route(f"{v1}/tools/{{name:str}}", self._guarded(self.any_tool), methods=["POST"]),
        ]
        routes += [
            Route(f"{v1}/{r.path}", self._guarded(self._resource(r)), methods=[r.method])
            for r in ROUTES
        ]
        routes += [
            Route(f"{v1}/events", self._guarded(self._async(self.events))),
            Route(f"{v1}/notifications", self._guarded(self._async(self.notifications))),
            Route(f"{v1}/devices", self._guarded(self._async(self.devices))),
            *self._chat_routes(v1),
        ]
        return Starlette(routes=routes, middleware=[
            Middleware(FailClosed),
            Middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts),
        ])  # fmt: skip
