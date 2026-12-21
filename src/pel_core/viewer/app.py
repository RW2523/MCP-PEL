"""The managed viewer (P8, ADR-0018): a person sees their own private artifacts, in a browser.

Raw artifact content reaches a person here and nowhere else: never an MCP host, and so never a
model (blueprint 9.4). The viewer is served by the gateway, which holds data authority, under
``/viewer``, with its own Keycloak client (audience and scope ``pel-viewer``), its own session
cookie and the ``managed_viewer`` recipient profile. Every read is authorized again: the session,
the registry identity, Cedar (``allow_artifact_access``, permitted only for the managed viewer)
and ownership in the store (tenant, user, agent, not deleted, not expired, digest still matching).
Each read is audited. Content goes out with an exact type and headers that keep the browser from
running or framing it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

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
from pel_core.policy import CedarPolicyEngine
from pel_core.schemas import ErrorCode, ReasonCode, TrustedContext
from pel_core.web.session import SessionStore
from pel_core.web.signin import SECURITY_HEADERS, SignIn, error, json_response

SESSION_COOKIE = "pel_viewer_session"
STATE_COOKIE = "pel_viewer_state"
LIST_ACTION = "viewer_list_artifacts"
VIEW_ACTION = "view_artifact"
CONTENT_TYPES = {
    "image/png": "image/png",
    "text/plain": "text/plain; charset=utf-8",
    "application/json": "text/plain; charset=utf-8",  # shown as text, never interpreted
}
CONTENT_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Disposition": "inline",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}


@dataclass
class Viewer:
    signin: SignIn
    policy: CedarPolicyEngine
    artifacts: ArtifactStore
    audit: AuditSink
    clock: Clock = utc_now
    static_dir: Path | None = None

    @property
    def sessions(self) -> SessionStore:
        return self.signin.sessions

    def _record(self, ctx: TrustedContext, action: str, outcome: Literal["allowed", "denied"],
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

    async def session(self, request: Request) -> Response:
        found = self.signin.identify(request)
        if found is None:
            return error("sign_in_required", 401)
        session, ctx = found
        return json_response({"user_id": ctx.user_id, "csrf": session.csrf})

    async def list_artifacts(self, request: Request, ctx: TrustedContext) -> Response:
        records = self.artifacts.list_for_owner(ctx, limit=100)
        return json_response({"artifacts": [
            {"artifact_id": r.id, "media_type": r.media_type, "size_bytes": r.size_bytes,
             "label": r.label, "created_at": r.created_at.isoformat(),
             "expires_at": r.expires_at.isoformat()} for r in records
        ]})  # fmt: skip

    async def content(self, request: Request) -> Response:
        found = self.signin.identify(request)
        if found is None:
            return error("sign_in_required", 401)
        _, ctx = found
        artifact_id = request.path_params["artifact_id"]
        decision = self.policy.allow_artifact_access(ctx, artifact_id)
        if not decision.allowed:
            self._record(ctx, VIEW_ACTION, "denied", decision.reason)
            return error("forbidden", 403)
        record = self.artifacts.describe(ctx, artifact_id)
        data = self.artifacts.read(ctx, artifact_id) if record is not None else None
        if record is None or data is None or record.media_type not in CONTENT_TYPES:
            # Someone else's, deleted, expired, altered on disk or unknown: indistinguishable.
            self._record(ctx, VIEW_ACTION, "denied", ReasonCode.EXPLICIT_DENY)
            return error("not_found", 404)
        self._record(ctx, VIEW_ACTION, "allowed")
        return Response(data, media_type=CONTENT_TYPES[record.media_type], headers=CONTENT_HEADERS)

    async def index(self, request: Request) -> Response:
        page = self.static_dir / "viewer.html" if self.static_dir else None
        if page is None or not page.is_file():
            return Response("viewer UI not built: run make console-build\n",
                            media_type="text/plain", headers=SECURITY_HEADERS)  # fmt: skip
        return FileResponse(page, headers=SECURITY_HEADERS)

    def app(self, allowed_hosts: list[str]) -> Starlette:
        def refused(ctx: TrustedContext, why: str) -> None:
            reason = ReasonCode.INVALID_INPUT if why == "csrf" else ReasonCode.NO_MATCHING_POLICY
            self._record(ctx, LIST_ACTION, "denied", reason)

        listing = self.signin.guarded(
            lambda ctx: self.policy.allow_execution(ctx, LIST_ACTION).allowed, refused
        )
        routes: list[BaseRoute] = [
            Route("/", self.index),
            Route("/auth/login", self.signin.login),
            Route("/auth/callback", self.signin.callback),
            Route("/auth/logout", self.signin.logout, methods=["POST"]),
            Route("/api/session", self.session),
            Route("/api/artifacts", listing(self.list_artifacts)),
            Route("/api/artifacts/{artifact_id:str}/content", self.content),
        ]
        if self.static_dir is not None and (self.static_dir / "assets").is_dir():
            routes.append(Mount("/assets", StaticFiles(directory=self.static_dir / "assets")))
        hosts = Middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
        return Starlette(routes=routes, middleware=[hosts])
