"""Sign-in routes and request checks shared by the console and the managed viewer (P8)."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import anyio
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from pel_core.schemas import TrustedContext
from pel_core.web.session import (
    BACKGROUND_HEADER,
    CSRF_HEADER,
    Session,
    SessionStore,
    csrf_ok,
    device_label,
)

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-store",
}

Refusal = Callable[[TrustedContext, str], None]
"""Called when a signed-in caller is refused (audit): (caller, why)."""
Handler = (
    Callable[[Request, TrustedContext], Awaitable[Response]]
    | Callable[[Request, TrustedContext], Response]
)
"""A guarded handler: async (reads the body itself) or plain (run in a worker thread)."""


def json_response(body: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(body, status_code=status, headers=SECURITY_HEADERS)


def error(code: str, status: int) -> JSONResponse:
    return json_response({"error": code}, status)


@dataclass
class SignIn:
    sessions: SessionStore
    session_cookie: str
    state_cookie: str
    prefix: str
    """Where the app is mounted ('' for the console, '/viewer' for the viewer)."""
    origin: str
    """The only Origin a state-changing request may come from."""
    secure_cookies: bool = False

    def _cookie(self, response: Response, name: str, value: str, *, max_age: int, path: str,
                same_site: Literal["strict", "lax"]) -> None:  # fmt: skip
        response.set_cookie(name, value, max_age=max_age, path=path, httponly=True,
                            secure=self.secure_cookies, samesite=same_site)  # fmt: skip

    def login(self, request: Request) -> Response:
        state, url = self.sessions.begin()
        response = RedirectResponse(url, status_code=302, headers=SECURITY_HEADERS)
        # Lax, and only on the callback path: the callback is a top-level navigation back from
        # Keycloak. The state binds the callback to the browser that started the sign-in.
        self._cookie(response, self.state_cookie, state, max_age=300,
                     path=f"{self.prefix}/auth", same_site="lax")  # fmt: skip
        return response

    def callback(self, request: Request) -> Response:
        code, state = request.query_params.get("code"), request.query_params.get("state")
        if not code or not state:
            return error("sign_in_failed", 400)
        session = self.sessions.complete(state, request.cookies.get(self.state_cookie), code)
        if session is None:
            return error("sign_in_failed", 400)
        session.label = device_label(request.headers.get("user-agent"))
        response = RedirectResponse(f"{self.prefix}/", status_code=302, headers=SECURITY_HEADERS)
        response.delete_cookie(self.state_cookie, path=f"{self.prefix}/auth")
        self._cookie(response, self.session_cookie, session.id, max_age=8 * 3600,
                     path=f"{self.prefix}/", same_site="strict")  # fmt: skip
        return response

    def logout(self, request: Request) -> Response:
        found = self.sessions.identify(request.cookies.get(self.session_cookie))
        if found is not None:
            session, _ = found
            if not self.writes_ok(request, session):
                return error("csrf", 403)
            self.sessions.end(session.id)
        response = json_response({"signed_out": True})
        response.delete_cookie(self.session_cookie, path=f"{self.prefix}/")
        return response

    def identify(self, request: Request) -> tuple[Session, TrustedContext] | None:
        return self.sessions.identify(
            request.cookies.get(self.session_cookie),
            active=request.headers.get(BACKGROUND_HEADER) is None,
        )

    def writes_ok(self, request: Request, session: Session) -> bool:
        return csrf_ok(session, request.headers.get(CSRF_HEADER), request.headers.get("origin"),
                       {self.origin})  # fmt: skip

    def guarded(
        self,
        allowed: Callable[[TrustedContext], bool],
        refused: Refusal,
        *,
        writes: bool = False,
    ) -> Callable[[Handler], Callable[[Request], Awaitable[Response]]]:
        """Session → registry identity → ``allowed`` (Cedar); CSRF and Origin for writes.

        Identity lookup, the policy check, refusal audit and a plain (non-async) handler run in
        a worker thread: they touch the database, Keycloak or files, and must not block the
        event loop, which the viewer shares with the MCP gateway (R23)."""

        def wrap(handler: Handler) -> Callable[[Request], Awaitable[Response]]:
            async def endpoint(request: Request) -> Response:
                found = await anyio.to_thread.run_sync(self.identify, request)
                if found is None:
                    return error("sign_in_required", 401)
                session, ctx = found
                if writes and not self.writes_ok(request, session):
                    await anyio.to_thread.run_sync(refused, ctx, "csrf")
                    return error("csrf", 403)
                if not await anyio.to_thread.run_sync(allowed, ctx):
                    await anyio.to_thread.run_sync(refused, ctx, "forbidden")
                    return error("forbidden", 403)
                if inspect.iscoroutinefunction(handler):
                    return await handler(request, ctx)  # type: ignore[no-any-return]
                return await anyio.to_thread.run_sync(handler, request, ctx)  # type: ignore[arg-type]

            return endpoint

        return wrap


@dataclass
class HostSignIn(SignIn):
    """Sign-in for an app served at two addresses (E4, ADR-0024): its own fields are the loopback
    sign-in, and ``public`` is a separate sign-in for the tailnet name, chosen by the request's
    Host. Each has its own Keycloak redirect address, allowed Origin, cookies (``Secure`` over
    https) and sessions, so a session started on one address is never valid on the other."""

    public: SignIn | None = None
    public_host: str | None = None

    def _for(self, request: Request) -> SignIn:
        if self.public is not None and request.headers.get("host") == self.public_host:
            return self.public
        return self

    def login(self, request: Request) -> Response:
        return SignIn.login(self._for(request), request)

    def callback(self, request: Request) -> Response:
        return SignIn.callback(self._for(request), request)

    def logout(self, request: Request) -> Response:
        return SignIn.logout(self._for(request), request)

    def identify(self, request: Request) -> tuple[Session, TrustedContext] | None:
        return SignIn.identify(self._for(request), request)

    def writes_ok(self, request: Request, session: Session) -> bool:
        return SignIn.writes_ok(self._for(request), request, session)
