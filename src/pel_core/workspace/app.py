"""The private AI workspace (W1, ADR-0035): a browser app for people, on the gateway.

Mounted at ``/workspace`` in the gateway process, like the managed viewer, with its own Keycloak
client, cookies and server-side sessions (``HostSignIn``). It is not a second platform: every tool
answer it shows comes from ``GatewayService`` (``visible_capabilities`` and ``call``), decided by
Cedar under the workspace client's ``external_safe`` profile, exactly as for an MCP host. Its own
state is a person's preferences and their own sessions. Every API answer is ``no-store``, writes
need the session's CSRF token and an allowed Origin, and each session has a request budget.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import anyio
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from pel_core.artifacts import ArtifactStore
from pel_core.audit.log import AuditEvent, AuditSink, new_event_id
from pel_core.clock import Clock, utc_now
from pel_core.errors import PelError
from pel_core.policy import CedarPolicyEngine
from pel_core.schemas import (
    CapabilityDefinition,
    ErrorCode,
    ReasonCode,
    SideEffectClass,
    TrustedContext,
)
from pel_core.web.body import INVALID, has_nul, load_json, read_limited
from pel_core.web.failclosed import FailClosed
from pel_core.web.media import media_response
from pel_core.web.session import SessionStore
from pel_core.web.signin import SECURITY_HEADERS, HostSignIn, SignIn, error, json_response
from pel_core.workspace.assistant import runs_directly
from pel_core.workspace.chat import ChatApi
from pel_core.workspace.manager import NOT_FROM_CHAT
from pel_core.workspace.preferences import Preferences, PreferenceStore
from pel_core.workspace.voice import VoiceApi

SESSION_COOKIE = "pel_workspace_session"
STATE_COOKIE = "pel_workspace_state"
USE_ACTION = "use_workspace"
PREFERENCES_ACTION = "workspace_preferences"
SESSIONS_ACTION = "workspace_sessions"
PREVIEW_ACTION = "workspace_preview"
"""A person's own picture, video or sound inside the page (owner, 2027-01-01, ADR-0061)."""
PREVIEWED = frozenset({"image/png", "image/jpeg", "video/mp4", "audio/wav"})
"""Each was rebuilt or checked before it was stored. Documents and JSON stay in the viewer."""
PREVIEW_LABELS = frozenset({"L0", "L1", "L2"})
PAGE_HEADERS = {
    **SECURITY_HEADERS,
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "connect-src 'self'; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    ),
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), display-capture=()",
}
"""The page: scripts, styles, its manifest and its service worker from itself only; no camera,
location or screen. The microphone opens only where voice sessions are on (``VOICE_HEADERS``)."""
VOICE_HEADERS = {
    **PAGE_HEADERS,
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=(), display-capture=()",
}
"""ADR-0050: this page itself may ask the person for their microphone; no frame or other site."""
WORKER_HEADERS = {
    **SECURITY_HEADERS,
    "Content-Type": "text/javascript; charset=utf-8",
    "Service-Worker-Allowed": "/workspace/",
    "Cache-Control": "no-cache",
}
STATIC_FILES = {
    "sw.js": ("workspace-sw.js", WORKER_HEADERS),
    "manifest.webmanifest": (
        "workspace.webmanifest",
        {**SECURITY_HEADERS, "Content-Type": "application/manifest+json",
         "Cache-Control": "no-cache"},
    ),
    "icon-192.png": ("workspace-icon-192.png", {**SECURITY_HEADERS, "Content-Type": "image/png",
                                                "Cache-Control": "max-age=86400"}),
    "icon-512.png": ("workspace-icon-512.png", {**SECURITY_HEADERS, "Content-Type": "image/png",
                                                "Cache-Control": "max-age=86400"}),
}  # fmt: skip
RATE_PER_SECOND = 10.0
RATE_BURST = 40.0
"""Each browser session's request budget: a burst of 40, then 10 a second (429 beyond)."""
DISCOVERY_TOOLS = ("list_models", "list_inference_backends")
WORKSPACE_TOOLS = frozenset({
    "store_artifact", "list_artifacts", "delete_artifact", "analyze_document",
    "index_document", "list_documents", "delete_document", "search_documents",
    "answer_from_documents", "build_knowledge_graph", "query_knowledge_graph", "answer_from_graph",
    "export_knowledge_graph", "delete_knowledge_graph",
    # ADR-0054, ADR-0056: the person's collections, cited summaries and comparisons
    "create_collection", "update_collection", "list_collections", "delete_collection",
    "summarize_documents", "compare_documents",
    "generate_structured_output",  # ADR-0047: the Structured screen
    "analyze_image", "generate_image", "get_job_status", "get_job_result", "cancel_job",
    "generate_video", "generate_video_from_image", "list_video_workflows",  # ADR-0038
    # W4 (ADR-0039): agents, the coder, workflows, schedules, history, approvals, access
    "list_agents", "run_agent", "apply_code_change", "list_workflows", "validate_workflow",
    "run_workflow", "schedule_task", "list_schedules", "cancel_schedule", "list_my_jobs",
    "list_my_approvals", "get_access_status", "request_access",
    # W5 (ADR-0044): live sessions; frames still come only from the managed viewer
    "start_vision_session", "get_vision_observations", "update_vision_session",
    "stop_vision_session",
    # ADR-0048: browser tasks; approvals are shown here and decided elsewhere
    # A1 (ADR-0050): recordings, spoken text and the voice session's lifetime
    "transcribe_audio", "generate_audio", "start_voice_session", "stop_voice_session",
    # ADR-0051: looking at and cutting the person's own stored videos
    "analyze_video", "process_video",
    "preview_execution", "verify_receipt",  # ADR-0060: the chat's Execution panel
    "list_automation_targets", "execute_browser_task", "get_computer_session",
    "stop_computer_session",
})  # fmt: skip
"""Tools the Knowledge screen calls by name (W3, ADR-0037), each through ``GatewayService.call``
under the person's context, exactly as an MCP host would: the gateway decides each call. Any other
name answers 404 here."""
TOOL_BODY_BYTES = 6_200_000
UPLOAD_BODY_BYTES = 22_600_000
"""``store_artifact`` only: a video of up to 16 MiB, base64 inside JSON (ADR-0051)."""
"""A stored file's base64 (``store_artifact``'s own limit) plus its JSON."""
KNOWLEDGE_TOOLS = ("list_documents", "list_artifacts")


TOOL_DENIED = frozenset({ErrorCode.POLICY_DENIED, ErrorCode.UNAUTHORIZED, ErrorCode.RELEASE_DENIED,
                         ErrorCode.APPROVAL_REQUIRED})  # fmt: skip


class Service(Protocol):
    """What the workspace uses of ``GatewayService``: the one authorization path."""

    def visible_capabilities(
        self, ctx: TrustedContext | None
    ) -> tuple[CapabilityDefinition, ...]: ...

    def permits(self, ctx: TrustedContext, name: str) -> bool | None: ...

    def call(self, ctx: TrustedContext | None, name: object, arguments: Any) -> dict[str, Any]: ...

    def live_text(self, ctx: TrustedContext, job_id: str) -> str | None: ...


@dataclass
class _Budget:
    tokens: float
    at: float


@dataclass
class RateLimit:
    per_second: float = RATE_PER_SECOND
    burst: float = RATE_BURST
    monotonic: Callable[[], float] = time.monotonic
    _budgets: dict[str, _Budget] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def allow(self, key: str) -> bool:
        now = self.monotonic()
        with self._lock:
            if len(self._budgets) > 4096:  # forget idle budgets; at most one per session
                self._budgets = {k: b for k, b in self._budgets.items() if now - b.at < 60}
            budget = self._budgets.setdefault(key, _Budget(self.burst, now))
            budget.tokens = min(self.burst, budget.tokens + (now - budget.at) * self.per_second)
            budget.at = now
            if budget.tokens < 1:
                return False
            budget.tokens -= 1
            return True


@dataclass
class Workspace:
    signin: SignIn
    service: Service
    policy: CedarPolicyEngine
    preferences: PreferenceStore
    audit: AuditSink
    groups: Mapping[str, str] = field(default_factory=dict)
    """Tool name → the catalog group it belongs to (``pel_core.catalog``)."""
    clock: Clock = utc_now
    static_dir: Path | None = None
    rate: RateLimit = field(default_factory=RateLimit)
    chat: ChatApi | None = None
    """Conversations, projects and memory (W2, ADR-0036)."""
    artifacts: ArtifactStore | None = None
    """The person's stored files, for previews in the page (ADR-0061)."""
    voice: VoiceApi | None = None
    """The microphone's side of a voice session (A1, ADR-0050)."""

    @property
    def sessions(self) -> SessionStore:
        """The loopback sign-in's sessions (tests open one from password-grant tokens)."""
        return self.signin.sessions

    def _stores(self) -> list[tuple[str, SessionStore]]:
        stores = [("loopback", self.signin.sessions)]
        if isinstance(self.signin, HostSignIn) and self.signin.public is not None:
            stores.append(("tailnet", self.signin.public.sessions))
        return stores

    def record(self, ctx: TrustedContext, action: str, outcome: Literal["allowed", "denied"],
                reason: ReasonCode | None = None) -> None:  # fmt: skip
        self.audit.record(
            AuditEvent(
                event_id=new_event_id(), at=self.clock(), action="call", outcome=outcome,
                user_id=ctx.user_id, tenant_id=ctx.tenant_id, client_id=ctx.client_id,
                session_id=ctx.session_id, capability=action,
                error_code=None if outcome == "allowed" else ErrorCode.POLICY_DENIED,
                reason=reason,
            )
        )  # fmt: skip

    def _allowed(self, ctx: TrustedContext) -> bool:
        return self.policy.allow_execution(ctx, USE_ACTION).allowed

    def _refused(self, ctx: TrustedContext, why: str) -> None:
        reason = ReasonCode.INVALID_INPUT if why == "csrf" else ReasonCode.NO_MATCHING_POLICY
        self.record(ctx, USE_ACTION, "denied", reason)

    def _tool(self, ctx: TrustedContext, name: str) -> dict[str, Any] | None:
        """A tool's released answer through the gateway, or None (not permitted or refused)."""
        if self.service.permits(ctx, name) is not True:
            return None
        try:
            return self.service.call(ctx, name, {})
        except PelError:
            return None

    # --- the API ---------------------------------------------------------------------------

    def session(self, request: Request, ctx: TrustedContext) -> Response:
        found = self.signin.identify(request)
        if found is None:
            return error("sign_in_required", 401)
        session, _ = found
        visible = {c.name for c in self.service.visible_capabilities(ctx)}
        sections = ["home", "tools", "settings", "sessions"]
        if visible & set(DISCOVERY_TOOLS):
            sections.insert(2, "models")
        if visible & set(KNOWLEDGE_TOOLS):
            sections.insert(1, "knowledge")
        if visible & {"generate_image", "generate_video", "generate_audio"}:
            sections.insert(sections.index("tools"), "studio")
        if "generate_structured_output" in visible:
            sections.insert(sections.index("tools"), "structured")  # ADR-0047
        if visible & {"list_my_jobs", "list_agents", "list_workflows"}:
            sections.insert(sections.index("tools"), "automation")  # W4 (ADR-0039)
        if "start_vision_session" in visible:
            sections.insert(sections.index("tools"), "live")  # W5 (ADR-0044)
        modes = self.chat.manager.modes(ctx) if self.chat is not None else []
        if modes:
            sections.insert(1, "chat")
        return json_response({
            "user_id": ctx.user_id, "roles": sorted(ctx.roles), "device_id": ctx.device_id,
            "device_enrolled": ctx.device_enrolled, "purpose": ctx.purpose,
            "csrf": session.csrf, "sections": sections, "api_version": "v1", "modes": modes,
            "voice": self.voice is not None and "start_voice_session" in visible,
            "memory_allowed": self.chat is not None and self.chat.memory_allowed(ctx),
        })  # fmt: skip

    def status(self, request: Request, ctx: TrustedContext) -> Response:
        system = self._tool(ctx, "get_system_status")
        return json_response({
            "gateway": "reachable",
            "state": system["state"] if system else "unknown",
            "emergency_stop": bool(system and system.get("emergency_stop")),
            "tools": system["tools"] if system else [],
        })  # fmt: skip

    def capabilities(self, request: Request, ctx: TrustedContext) -> Response:
        tools = [
            {
                "name": c.name,
                "description": c.description,
                "group": self.groups.get(c.name, "Other"),
                "kind": "read" if c.side_effect is SideEffectClass.NONE else "write",
                "destructive": c.destructive,
                # ADR-0060: the form of a tool used from the chat
                "input_schema": c.input_schema,
                "runs_directly": runs_directly(c),
                "from_chat": c.name not in NOT_FROM_CHAT,
            }
            for c in sorted(self.service.visible_capabilities(ctx), key=lambda c: c.name)
        ]
        order = list(dict.fromkeys(self.groups.values()))
        groups = sorted({t["group"] for t in tools}, key=lambda g: (
            order.index(g) if g in order else len(order), g))  # fmt: skip
        return json_response({"tools": tools, "groups": groups})

    def models(self, request: Request, ctx: TrustedContext) -> Response:
        listed = self._tool(ctx, "list_models")
        backends = self._tool(ctx, "list_inference_backends")
        return json_response({
            "models": listed["models"] if listed else [],
            "backends": backends["backends"] if backends else [],
        })  # fmt: skip

    def get_preferences(self, request: Request, ctx: TrustedContext) -> Response:
        return json_response(self.preferences.get(ctx.tenant_id, ctx.user_id).model_dump())

    async def put_preferences(self, request: Request, ctx: TrustedContext) -> Response:
        body = await read_limited(request, 1024)
        if body is None:
            return error("too_large", 413)
        try:
            chosen = Preferences.model_validate_json(body)
        except ValidationError:
            return error("invalid", 422)
        if chosen.memory_enabled and (
            self.chat is None or not await anyio.to_thread.run_sync(self.chat.memory_allowed, ctx)
        ):
            return error("not_permitted", 403)
        await anyio.to_thread.run_sync(self.preferences.put, ctx.tenant_id, ctx.user_id, chosen)
        await anyio.to_thread.run_sync(self.record, ctx, PREFERENCES_ACTION, "allowed")
        return json_response(chosen.model_dump())

    def sessions_of(self, user_id: str, current: str | None = None) -> list[dict[str, Any]]:
        """A person's workspace browser sessions: coarse labels and ages, never a cookie value
        (also shown by the application API's ``devices``, AP3)."""
        now = time.monotonic()
        listed = []
        for address, store in self._stores():
            for s in store.of_user(user_id):
                listed.append({
                    "handle": s.handle, "label": s.label, "address": address,
                    "current": s.id == current,
                    "started_seconds_ago": max(0, int(now - s.created)),
                    "seen_seconds_ago": max(0, int(now - s.last_seen)),
                })  # fmt: skip
        return listed

    def list_sessions(self, request: Request, ctx: TrustedContext) -> Response:
        listed = self.sessions_of(ctx.user_id, request.cookies.get(SESSION_COOKIE))
        return json_response({"sessions": listed, "device_id": ctx.device_id})

    def end_session(self, request: Request, ctx: TrustedContext) -> Response:
        handle = request.path_params["handle"]
        ended = any(store.end_handle(ctx.user_id, handle) for _, store in self._stores())
        self.record(ctx, SESSIONS_ACTION, "allowed" if ended else "denied",
                     None if ended else ReasonCode.INVALID_INPUT)  # fmt: skip
        return json_response({"ended": True}) if ended else error("not_found", 404)

    def end_others(self, request: Request, ctx: TrustedContext) -> Response:
        current = request.cookies.get(SESSION_COOKIE) or ""
        ended = sum(store.end_others(ctx.user_id, current) for _, store in self._stores())
        self.record(ctx, SESSIONS_ACTION, "allowed")
        return json_response({"ended": ended})

    async def call_tool(self, request: Request, ctx: TrustedContext) -> Response:
        """One allowlisted tool through the gateway's call path (W3): the same Cedar policies,
        release checks, receipts and audit as an MCP call. A refusal is passed on as its code."""
        name = request.path_params["name"]
        if name not in WORKSPACE_TOOLS:
            return error("not_found", 404)
        body = await read_limited(
            request, UPLOAD_BODY_BYTES if name == "store_artifact" else TOOL_BODY_BYTES
        )
        if body is None:
            return error("too_large", 413)
        arguments = load_json(body or b"{}")
        if arguments is INVALID or not isinstance(arguments, dict):
            return error("invalid", 422)

        def call() -> Response:
            try:
                return json_response(self.service.call(ctx, name, arguments))
            except PelError as e:
                status = (403 if e.code in TOOL_DENIED
                          else 422 if e.code is ErrorCode.INVALID_SCHEMA
                          else 410 if e.code is ErrorCode.RESULT_EXPIRED
                          else 409 if e.code in (ErrorCode.RESOURCE_QUEUED, ErrorCode.CANCELED,
                                                 ErrorCode.TIMEOUT, ErrorCode.QUOTA_EXCEEDED)
                          else 503)  # fmt: skip
                if e.review_id is not None:  # which approval request to wait for (W4)
                    return json_response({"error": e.code.value.lower(), "review_id": e.review_id},
                                         status=status)  # fmt: skip
                return error(e.code.value.lower(), status)

        return await anyio.to_thread.run_sync(call)

    def preview(self, request: Request, ctx: TrustedContext) -> Response:
        """The person's own picture, video or sound (ADR-0061): Cedar, then ownership, label and
        digest in the store, and every view audited, as in the managed viewer."""
        artifact_id = request.path_params["artifact_id"]
        decision = self.policy.allow_execution(ctx, PREVIEW_ACTION)
        if not decision.allowed or self.artifacts is None:
            self.record(ctx, PREVIEW_ACTION, "denied", decision.reason)
            return error("forbidden", 403)
        found = self.artifacts.describe(ctx, artifact_id)
        shown = (
            found is not None and found.media_type in PREVIEWED and found.label in PREVIEW_LABELS
        )
        data = self.artifacts.read(ctx, artifact_id) if shown else None
        if found is None or data is None:
            # Someone else's, deleted, expired, altered, L3 or another kind: indistinguishable.
            self.record(ctx, PREVIEW_ACTION, "denied", ReasonCode.EXPLICIT_DENY)
            return error("not_found", 404)
        response, started = media_response(request, data, found.media_type)
        if started:
            self.record(ctx, PREVIEW_ACTION, "allowed")
        return response

    # --- the page and its files -------------------------------------------------------------

    async def index(self, request: Request) -> Response:
        page = self.static_dir / "workspace.html" if self.static_dir else None
        if page is None or not page.is_file():
            return Response("workspace UI not built: run make console-build\n",
                            media_type="text/plain", headers=SECURITY_HEADERS)  # fmt: skip
        return FileResponse(page, headers=PAGE_HEADERS if self.voice is None else VOICE_HEADERS)

    def _file(self, served: str) -> Callable[[Request], Awaitable[Response]]:
        name, headers = STATIC_FILES[served]

        async def send(request: Request) -> Response:
            path = self.static_dir / name if self.static_dir else None
            if path is None or not path.is_file():
                return error("not_found", 404)
            return FileResponse(path, headers=headers)

        return send

    def _limited(
        self, endpoint: Callable[[Request], Awaitable[Response]]
    ) -> Callable[[Request], Awaitable[Response]]:
        async def limited(request: Request) -> Response:
            cookie = request.cookies.get(SESSION_COOKIE)
            source = cookie or (request.client.host if request.client else "anonymous")
            key = hashlib.sha256(source.encode()).hexdigest()  # budget per session, never logged
            if not self.rate.allow(key):
                return error("rate_limited", 429)
            if has_nul(list(request.path_params.values())) or has_nul(
                list(request.query_params.values())
            ):  # an id or a search PostgreSQL could never hold (W6)
                return error("invalid", 422)
            return await endpoint(request)

        return limited

    def app(self, allowed_hosts: list[str]) -> Starlette:
        read = self.signin.guarded(self._allowed, self._refused)
        write = self.signin.guarded(self._allowed, self._refused, writes=True)
        api = "/api/v1"
        routes: list[BaseRoute] = [
            Route("/", self.index),
            Route("/auth/login", self.signin.login),
            Route("/auth/callback", self.signin.callback),
            Route("/auth/logout", self.signin.logout, methods=["POST"]),
            Route(f"{api}/session", self._limited(read(self.session))),
            Route(f"{api}/status", self._limited(read(self.status))),
            Route(f"{api}/capabilities", self._limited(read(self.capabilities))),
            Route(f"{api}/models", self._limited(read(self.models))),
            Route(f"{api}/preferences", self._limited(read(self.get_preferences))),
            Route(f"{api}/preferences", self._limited(write(self.put_preferences)),
                  methods=["PUT"]),
            Route(f"{api}/sessions", self._limited(read(self.list_sessions))),
            Route(f"{api}/sessions/end-others", self._limited(write(self.end_others)),
                  methods=["POST"]),
            Route(f"{api}/sessions/{{handle:str}}", self._limited(write(self.end_session)),
                  methods=["DELETE"]),
        ]  # fmt: skip
        routes.append(Route(f"{api}/tools/{{name:str}}", self._limited(write(self.call_tool)),
                            methods=["POST"]))  # fmt: skip
        if self.artifacts is not None:
            routes.append(Route(f"{api}/previews/{{artifact_id:str}}",
                                self._limited(read(self.preview))))  # fmt: skip
        if self.chat is not None:
            routes += self.chat.routes(api, read, write, self._limited)
        if self.voice is not None:
            routes += self.voice.routes(api, read, write, self._limited)
        routes += [Route(f"/{served}", self._file(served)) for served in STATIC_FILES]
        if self.static_dir is not None and (self.static_dir / "assets").is_dir():
            routes.append(Mount("/assets", StaticFiles(directory=self.static_dir / "assets")))
        hosts = Middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
        # FailClosed inside the app: a mounted app's own error page would answer first (W6).
        return Starlette(routes=routes, middleware=[Middleware(FailClosed), hosts])
