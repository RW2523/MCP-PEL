"""Browser sign-in for the operator console and the managed viewer (P8).

OpenID Connect authorization code flow with PKCE (S256) against MCP-PEL's Keycloak, through a
confidential client per web app. Tokens never reach the browser: the server keeps them in a
session it looks up by a random cookie (HttpOnly, SameSite=Strict; the console and viewer are
served on loopback http only, so ``Secure`` is not set). Every request:
1. finds the session (idle timeout, absolute lifetime);
2. refreshes the access token if it expired (a disabled user or an ended Keycloak session fails
   here);
3. verifies the access token for this app's own audience and scope (a gateway token, or the
   other app's, is refused);
4. resolves the identity again from MCP-PEL's registry, so revocation and role changes apply at
   once.
State-changing requests also need the session's CSRF token in the ``X-PEL-CSRF`` header and an
allowed ``Origin``. Sessions live in memory: a restart signs everyone out, which is safe.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx2
import jwt

from pel_core.identity.tokens import JwtVerifier, VerifiedToken
from pel_core.schemas import TrustedContext

Transport = httpx2.BaseTransport
"""An HTTP transport, for tests that answer for Keycloak in process."""
CSRF_HEADER = "x-pel-csrf"
BACKGROUND_HEADER = "x-pel-background"
"""A page marks the requests it makes on its own (status, polling) with this. They are answered
like any other but are not activity: an unattended page signs out after ``IDLE_SECONDS``. It can
only shorten a session, so nothing depends on a caller being honest about it."""
STATE_TTL_SECONDS = 300
IDLE_SECONDS = 15 * 60
ABSOLUTE_SECONDS = 8 * 3600
MAX_SESSIONS = 256
MAX_PENDING = 64


class Resolver(Protocol):
    def resolve_verified(self, token: VerifiedToken) -> TrustedContext | None: ...


@dataclass(frozen=True)
class OidcClient:
    """One confidential web client. ``token_endpoint`` is reached over loopback; the browser is
    sent to ``authorization_endpoint`` (Keycloak's public name)."""

    client_id: str
    client_secret: str
    authorization_endpoint: str
    token_endpoint: str
    redirect_uri: str
    scope: str
    transport: httpx2.BaseTransport | None = None

    def authorization_url(self, state: str, nonce: str, verifier: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        query = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": f"openid {self.scope}",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
        return f"{self.authorization_endpoint}?{urlencode(query)}"

    def _token(self, form: dict[str, str]) -> dict[str, Any] | None:
        try:
            with httpx2.Client(
                timeout=10, follow_redirects=False, transport=self.transport
            ) as http:
                response = http.post(
                    self.token_endpoint,
                    data={**form, "client_id": self.client_id, "client_secret": self.client_secret},
                )
        except httpx2.HTTPError:
            return None
        if response.status_code != 200:
            return None
        body = response.json()
        return (
            body if isinstance(body, dict) and isinstance(body.get("access_token"), str) else None
        )

    def exchange(self, code: str, verifier: str) -> dict[str, Any] | None:
        return self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": verifier,
            }
        )

    def refresh(self, refresh_token: str) -> dict[str, Any] | None:
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})


@dataclass
class Session:
    id: str
    csrf: str
    access_token: str
    refresh_token: str | None
    access_expires: float
    created: float
    last_seen: float
    user_id: str = ""
    """Whose session it is (W1: a person lists and ends their own sessions)."""
    handle: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    """A separate public name for the session, never the cookie value (W1, ADR-0035)."""
    label: str = "Browser"
    """A coarse, fixed description of the browser (``device_label``), shown to its owner."""
    refreshing: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    """One refresh at a time per session: Keycloak rotates refresh tokens, so two concurrent
    refreshes with the same token would sign the person out (R44)."""


@dataclass
class _Pending:
    verifier: str
    nonce: str
    created: float


@dataclass
class SessionStore:
    """Server-side sessions and pending sign-ins for one web app."""

    oidc: OidcClient
    verifier: JwtVerifier
    resolver: Resolver
    monotonic: Callable[[], float] = time.monotonic
    _sessions: dict[str, Session] = field(default_factory=dict)
    _pending: dict[str, _Pending] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    # --- sign-in ----------------------------------------------------------------------------

    def begin(self) -> tuple[str, str]:
        """(state, the URL to send the browser to). The state is single-use and short-lived."""
        now = self.monotonic()
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        with self._lock:
            self._expire(now)
            if len(self._pending) >= MAX_PENDING:
                oldest = min(self._pending, key=lambda k: self._pending[k].created)
                del self._pending[oldest]
            self._pending[state] = _Pending(verifier, nonce, now)
        return state, self.oidc.authorization_url(state, nonce, verifier)

    def complete(self, state: str, bound_state: str | None, code: str) -> Session | None:
        """Finish a sign-in. ``bound_state`` is the state from the browser's own cookie: the
        callback must come back to the browser that started it."""
        if not bound_state or not same(state, bound_state):
            return None
        with self._lock:
            pending = self._pending.pop(state, None)
        if pending is None or self.monotonic() - pending.created > STATE_TTL_SECONDS:
            return None
        tokens = self.oidc.exchange(code, pending.verifier)
        if tokens is None or not self._id_token_matches(tokens, pending.nonce):
            return None
        return self.open_session(tokens)

    def _id_token_matches(self, tokens: dict[str, Any], nonce: str) -> bool:
        """The ID token answers this sign-in (R22: the nonce was sent but never checked).

        It came straight from the token endpoint over the loopback back channel to MCP-PEL's own
        Keycloak, so, as OpenID Connect Core 3.1.3.7 allows, its signature is not re-checked
        here; its nonce, audience and subject are. The session itself rests on the access token,
        which ``open_session`` verifies fully."""
        id_token, access = tokens.get("id_token"), tokens.get("access_token")
        if not isinstance(id_token, str) or not isinstance(access, str):
            return False
        try:
            claims = jwt.decode(id_token, options={"verify_signature": False})
            subject = jwt.decode(access, options={"verify_signature": False}).get("sub")
        except jwt.PyJWTError:
            return False
        audience = claims.get("aud")
        audiences = audience if isinstance(audience, list) else [audience]
        return (
            isinstance(claims.get("nonce"), str)
            and same(claims["nonce"], nonce)
            and self.oidc.client_id in audiences
            and claims.get("sub") == subject
        )

    def open_session(self, tokens: dict[str, Any]) -> Session | None:
        """A session for tokens just obtained from the token endpoint, if they identify someone
        the registry knows (this app's audience and scope). Not reachable over HTTP except
        through ``complete``."""
        access = tokens.get("access_token")
        ctx = self._identity(access) if isinstance(access, str) else None
        if not isinstance(access, str) or ctx is None:
            return None
        now = self.monotonic()
        session = Session(
            id=secrets.token_urlsafe(32),
            csrf=secrets.token_urlsafe(32),
            access_token=access,
            refresh_token=tokens.get("refresh_token"),
            access_expires=now + float(tokens.get("expires_in", 60)) - 5,
            created=now,
            last_seen=now,
            user_id=ctx.user_id,
        )
        with self._lock:
            self._expire(now)
            if len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions, key=lambda k: self._sessions[k].last_seen)
                del self._sessions[oldest]
            self._sessions[session.id] = session
        return session

    def end(self, session_id: str | None) -> None:
        if session_id:
            with self._lock:
                self._sessions.pop(session_id, None)

    def of_user(self, user_id: str) -> list[Session]:
        """A person's live sessions in this app (W1), newest first."""
        with self._lock:
            self._expire(self.monotonic())
            mine = [s for s in self._sessions.values() if user_id and s.user_id == user_id]
        return sorted(mine, key=lambda s: s.created, reverse=True)

    def end_handle(self, user_id: str, handle: str) -> bool:
        """End one of the person's own sessions by its public handle; someone else's handle
        ends nothing and reads like an unknown one."""
        with self._lock:
            for key, session in list(self._sessions.items()):
                if session.user_id == user_id and same(session.handle, handle):
                    del self._sessions[key]
                    return True
        return False

    def end_others(self, user_id: str, keep: str) -> int:
        """End every session of the person except the one with id ``keep``."""
        with self._lock:
            doomed = [k for k, s in self._sessions.items() if s.user_id == user_id and k != keep]
            for key in doomed:
                del self._sessions[key]
        return len(doomed)

    # --- each request ------------------------------------------------------------------------

    def identify(
        self, session_id: str | None, *, active: bool = True
    ) -> tuple[Session, TrustedContext] | None:
        """The session and the caller as the registry knows them now, or None (sign in again).
        ``active``: whether a person caused the request (it restarts the idle time)."""
        if not session_id:
            return None
        now = self.monotonic()
        with self._lock:
            self._expire(now)
            session = self._sessions.get(session_id)
        if session is None:
            return None
        if now >= session.access_expires:
            with session.refreshing:
                if self.monotonic() >= session.access_expires:  # not refreshed meanwhile
                    tokens = (
                        self.oidc.refresh(session.refresh_token) if session.refresh_token else None
                    )
                    if tokens is None:
                        self.end(session_id)
                        return None
                    session.access_token = str(tokens["access_token"])
                    session.refresh_token = tokens.get("refresh_token", session.refresh_token)
                    session.access_expires = now + float(tokens.get("expires_in", 60)) - 5
        ctx = self._identity(session.access_token)
        if ctx is None:
            self.end(session_id)
            return None
        if active:
            session.last_seen = now
        return session, ctx

    def _identity(self, access_token: str) -> TrustedContext | None:
        verified = self.verifier.verify(access_token)
        return None if verified is None else self.resolver.resolve_verified(verified)

    def _expire(self, now: float) -> None:
        for key in [k for k, p in self._pending.items() if now - p.created > STATE_TTL_SECONDS]:
            del self._pending[key]
        for key in [
            k
            for k, s in self._sessions.items()
            if now - s.last_seen > IDLE_SECONDS or now - s.created > ABSOLUTE_SECONDS
        ]:
            del self._sessions[key]


_BROWSERS = (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
             ("Safari/", "Safari"))  # fmt: skip
_SYSTEMS = (("iPhone", "iOS"), ("iPad", "iPadOS"), ("Android", "Android"),
            ("Mac OS X", "macOS"), ("Windows", "Windows"), ("Linux", "Linux"))  # fmt: skip


def device_label(user_agent: str | None) -> str:
    """A fixed, coarse name for a browser from its User-Agent ("Chrome on macOS"): one of a few
    known words each, never the header itself (it is caller-controlled)."""
    agent = (user_agent or "")[:512]
    browser = next((name for mark, name in _BROWSERS if mark in agent), "Browser")
    system = next((name for mark, name in _SYSTEMS if mark in agent), None)
    return f"{browser} on {system}" if system else browser


def same(given: str, expected: str) -> bool:
    """Constant-time equality for text a client sent. ``hmac.compare_digest`` refuses non-ASCII
    strings with a TypeError, which a crafted handle, state or header would turn into a server
    error; compared as UTF-8 bytes it is simply unequal (W6)."""
    return hmac.compare_digest(given.encode(), expected.encode())


def csrf_ok(session: Session, header: str | None, origin: str | None, allowed: set[str]) -> bool:
    """A state-changing request carries the session's CSRF token and comes from an allowed
    origin (SameSite=Strict already keeps the cookie off cross-site requests)."""
    return (
        header is not None
        and same(header, session.csrf)
        and origin is not None
        and origin in allowed
    )
