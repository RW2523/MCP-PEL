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

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import anyio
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
from pel_core.hr import HrRecords
from pel_core.media.pptx import PPTX
from pel_core.policy import CedarPolicyEngine
from pel_core.schemas import ErrorCode, ReasonCode, TrustedContext
from pel_core.vision.live import MAX_FRAME_BYTES, LiveFrames, owner_of
from pel_core.web.session import SessionStore
from pel_core.web.signin import SECURITY_HEADERS, SignIn, error, json_response

SESSION_COOKIE = "pel_viewer_session"
STATE_COOKIE = "pel_viewer_state"
LIST_ACTION = "viewer_list_artifacts"
VIEW_ACTION = "view_artifact"
HR_ACTION = "view_hr_records"
"""Individual HR records (owner decision 2026-12-23): hr_admin, an hr_case grant, this viewer."""
HR_RESOURCE, HR_OPERATION = "hr_records", "view_records"
VISION_ACTION = "viewer_vision"
"""The camera page (E4, ADR-0024): list one's live sessions, post frames, read observations."""
PAGE_HEADERS = {
    **SECURITY_HEADERS,
    "Permissions-Policy": "camera=(self), microphone=(), geolocation=(), display-capture=()",
}
"""The page may use the camera (live vision, E4) and nothing else of the device."""
PUSH_STATUS = {"accepted": 202, "too_soon": 429, "invalid": 415, "not_found": 404}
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
    frames: LiveFrames | None = None
    """Live vision slots (E4); None when live vision is off."""
    hr: HrRecords | None = None
    """The HR managed view's data access; None when its database role is not set up."""
    decks: Callable[[TrustedContext, str], str | None] | None = None
    """A stored .pptx as its slides' text (the confined extractor); None when it is off."""

    @property
    def sessions(self) -> SessionStore:
        return self.signin.sessions

    def _record(self, ctx: TrustedContext, action: str, outcome: Literal["allowed", "denied"],
                reason: ReasonCode | None = None, resource: str | None = None) -> None:  # fmt: skip
        self.audit.record(
            AuditEvent(
                event_id=new_event_id(), at=self.clock(), action="call", outcome=outcome,
                user_id=ctx.user_id, tenant_id=ctx.tenant_id, client_id=ctx.client_id,
                session_id=ctx.session_id, capability=action,
                error_code=None if outcome == "allowed" else ErrorCode.POLICY_DENIED,
                reason=reason, resource=resource,
            )
        )  # fmt: skip

    def session(self, request: Request) -> Response:
        found = self.signin.identify(request)
        if found is None:
            return error("sign_in_required", 401)
        session, ctx = found
        hr = self.hr is not None and self._hr_allowed(ctx)
        return json_response({"user_id": ctx.user_id, "csrf": session.csrf, "hr_records": hr})

    # --- the HR managed view (owner decision 2026-12-23) -----------------------------------------

    def _hr_allowed(self, ctx: TrustedContext) -> bool:
        if not self.policy.allow_execution(ctx, HR_ACTION).allowed:
            return False
        return self.policy.authorize_read(ctx, HR_ACTION, HR_RESOURCE, HR_OPERATION).allowed

    def _hr_context(self, request: Request) -> TrustedContext | Response:
        found = self.signin.identify(request)
        if found is None:
            return error("sign_in_required", 401)
        _, ctx = found
        if self.hr is None or not self._hr_allowed(ctx):
            self._record(ctx, HR_ACTION, "denied", ReasonCode.NO_MATCHING_POLICY)
            return error("forbidden", 403)
        return ctx

    def hr_departments(self, request: Request) -> Response:
        ctx = self._hr_context(request)
        if isinstance(ctx, Response):
            return ctx
        assert self.hr is not None  # noqa: S101 - checked in _hr_context
        listed = self.hr.departments(ctx.tenant_id)  # the person's own tenant, never the request's
        self._record(ctx, HR_ACTION, "allowed")
        return json_response({"departments": listed})  # no-store, like every JSON response

    def hr_records(self, request: Request) -> Response:
        ctx = self._hr_context(request)
        if isinstance(ctx, Response):
            return ctx
        assert self.hr is not None  # noqa: S101 - checked in _hr_context
        records = self.hr.records(ctx.tenant_id, request.path_params["department"])
        if records is None:
            self._record(ctx, HR_ACTION, "denied", ReasonCode.INVALID_INPUT)
            return error("not_found", 404)
        # Every record view is audited with its department (checked by the reader's pattern).
        self._record(ctx, HR_ACTION, "allowed", resource=request.path_params["department"])
        return json_response({"records": records})

    def list_artifacts(self, request: Request, ctx: TrustedContext) -> Response:
        records = self.artifacts.list_for_owner(ctx, limit=100)
        return json_response({"artifacts": [
            {"artifact_id": r.id, "media_type": r.media_type, "size_bytes": r.size_bytes,
             "label": r.label, "created_at": r.created_at.isoformat(),
             "expires_at": r.expires_at.isoformat()} for r in records
        ]})  # fmt: skip

    def content(self, request: Request) -> Response:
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
        if record is not None and record.media_type == PPTX and self.decks is not None:
            # A deck is shown as its slides' text, never as the file (remediation: PPTX view).
            shown = self.decks(ctx, artifact_id)
            if shown is None:
                self._record(ctx, VIEW_ACTION, "denied", ReasonCode.EXPLICIT_DENY)
                return error("not_found", 404)
            self._record(ctx, VIEW_ACTION, "allowed")
            return Response(shown.encode(), media_type=CONTENT_TYPES["text/plain"],
                            headers=CONTENT_HEADERS)  # fmt: skip
        data = self.artifacts.read(ctx, artifact_id) if record is not None else None
        if record is None or data is None or record.media_type not in CONTENT_TYPES:
            # Someone else's, deleted, expired, altered on disk or unknown: indistinguishable.
            self._record(ctx, VIEW_ACTION, "denied", ReasonCode.EXPLICIT_DENY)
            return error("not_found", 404)
        self._record(ctx, VIEW_ACTION, "allowed")
        return Response(data, media_type=CONTENT_TYPES[record.media_type], headers=CONTENT_HEADERS)

    # --- live vision (E4, ADR-0024) -----------------------------------------------------------

    def vision_sessions(self, request: Request, ctx: TrustedContext) -> Response:
        frames = self.frames
        sessions = frames.sessions(owner_of(ctx)) if frames is not None else []
        return json_response({"sessions": sessions})

    async def push_frame(self, request: Request, ctx: TrustedContext) -> Response:
        """One camera frame, held in memory only (never stored, never logged)."""
        if self.frames is None:
            return error("not_found", 404)
        declared = request.headers.get("content-length")
        if declared is None or not declared.isdigit() or int(declared) > MAX_FRAME_BYTES:
            return error("too_large", 413)
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_FRAME_BYTES:
                return error("too_large", 413)
        outcome = self.frames.push(request.path_params["session_id"], owner_of(ctx), bytes(body))
        body.clear()
        if outcome != "accepted":
            await anyio.to_thread.run_sync(
                self._record, ctx, VISION_ACTION, "denied", ReasonCode.INVALID_INPUT
            )
        return json_response({"outcome": outcome}, status=PUSH_STATUS[outcome])

    def observations(self, request: Request, ctx: TrustedContext) -> Response:
        since = request.query_params.get("since", "0")
        live = (
            self.frames.read(request.path_params["session_id"], owner_of(ctx),
                             int(since) if since.isdigit() else 0)
            if self.frames is not None else None
        )  # fmt: skip
        if live is None:
            return error("not_found", 404)
        return json_response(live)

    async def index(self, request: Request) -> Response:
        page = self.static_dir / "viewer.html" if self.static_dir else None
        if page is None or not page.is_file():
            return Response("viewer UI not built: run make console-build\n",
                            media_type="text/plain", headers=SECURITY_HEADERS)  # fmt: skip
        return FileResponse(page, headers=PAGE_HEADERS)

    def app(self, allowed_hosts: list[str]) -> Starlette:
        def refused(ctx: TrustedContext, why: str) -> None:
            reason = ReasonCode.INVALID_INPUT if why == "csrf" else ReasonCode.NO_MATCHING_POLICY
            self._record(ctx, LIST_ACTION, "denied", reason)

        listing = self.signin.guarded(
            lambda ctx: self.policy.allow_execution(ctx, LIST_ACTION).allowed, refused
        )

        def refused_vision(ctx: TrustedContext, why: str) -> None:
            reason = ReasonCode.INVALID_INPUT if why == "csrf" else ReasonCode.NO_MATCHING_POLICY
            self._record(ctx, VISION_ACTION, "denied", reason)

        def vision_allowed(ctx: TrustedContext) -> bool:
            return self.policy.allow_execution(ctx, VISION_ACTION).allowed

        vision = self.signin.guarded(vision_allowed, refused_vision)
        vision_write = self.signin.guarded(vision_allowed, refused_vision, writes=True)
        routes: list[BaseRoute] = [
            Route("/", self.index),
            Route("/auth/login", self.signin.login),
            Route("/auth/callback", self.signin.callback),
            Route("/auth/logout", self.signin.logout, methods=["POST"]),
            Route("/api/session", self.session),
            Route("/api/artifacts", listing(self.list_artifacts)),
            Route("/api/artifacts/{artifact_id:str}/content", self.content),
            Route("/api/hr/departments", self.hr_departments),
            Route("/api/hr/records/{department:str}", self.hr_records),
        ]
        if self.frames is not None:
            routes += [
                Route("/api/vision/sessions", vision(self.vision_sessions)),
                Route("/api/vision/sessions/{session_id:str}/frames",
                      vision_write(self.push_frame), methods=["POST"]),
                Route("/api/vision/sessions/{session_id:str}/observations",
                      vision(self.observations)),
            ]  # fmt: skip
        if self.static_dir is not None and (self.static_dir / "assets").is_dir():
            routes.append(Mount("/assets", StaticFiles(directory=self.static_dir / "assets")))
        hosts = Middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
        return Starlette(routes=routes, middleware=[hosts])
