"""A small client for the MCP-PEL application API (AP4, ADR-0045). Python 3.11+, no packages.

Copy it into an application or read it as the reference for one in another language. It shows the
parts that are easy to get wrong:

- sign-in with the system browser: authorization code with PKCE (S256), a random ``state`` and
  ``nonce``, and a listener on a loopback address that answers one sign-in and closes;
- tokens live in this process's memory only: never in a file, a log, an address or ``repr``;
- a token goes only to the API it is for: no redirect is followed and no proxy is used, and plain
  http is allowed to this machine only;
- a refused token is renewed once; when that fails the person must sign in again;
- the API's codes are errors a program can act on, never text to parse.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import http.server
import json
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, quote, urlencode, urlsplit

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
MAX_ANSWER = 16_000_000


class PelError(Exception):
    """Something the caller can act on. Carries a code, never a token."""


class SignInRequired(PelError):
    """No usable session: sign the person in again (or access was revoked)."""


class Unreachable(PelError):
    """The Spark did not answer."""


class Refused(PelError):
    """The API refused the request with one of its codes."""

    def __init__(self, status: int, code: str, review_id: str | None = None) -> None:
        super().__init__(f"{status} {code}" + (f" ({review_id})" if review_id else ""))
        self.status, self.code, self.review_id = status, code, review_id


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could carry the token to another place: treat it as the answer it is."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _checked(url: str) -> str:
    """The address without a trailing slash, if it is https or this machine."""
    parts = urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in LOOPBACK):
        raise ValueError("use https, or http on this machine only")
    if parts.query or parts.fragment or parts.username:
        raise ValueError("a base address has no query, fragment or user name")
    return url.rstrip("/")


def _open(
    method: str, url: str, data: bytes | None, headers: dict[str, str], timeout: float
) -> tuple[int, bytes]:
    """One exchange; every ``url`` starts with a base address ``_checked`` accepted."""
    request = urllib.request.Request(url, data, headers, method=method)  # noqa: S310
    opener = urllib.request.build_opener(
        _NoRedirect, urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )  # fmt: skip
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(MAX_ANSWER)
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.read(MAX_ANSWER)
    except (urllib.error.URLError, OSError) as error:
        raise Unreachable(type(error).__name__) from None


def _parsed(raw: bytes) -> dict[str, Any]:
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _random(size: int = 32) -> str:
    return secrets.token_urlsafe(size)


def challenge(verifier: str) -> str:
    """The PKCE S256 challenge of a verifier (RFC 7636)."""
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _claims(token: str) -> dict[str, Any]:
    """An ID token's claims. It came straight from the token endpoint, so its signature need not
    be checked again (OpenID Connect Core 3.1.3.7); the API verifies the access token itself."""
    try:
        payload = token.split(".")[1]
        return _parsed(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        return {}


@dataclass
class _Tokens:
    access: str = field(repr=False)
    refresh: str | None = field(repr=False)
    expires: float


@dataclass
class Session:
    """One person's sign-in through one application."""

    issuer: str
    client_id: str
    redirect_port: int = 8912
    back_channel: str | None = None
    """The issuer's address for the token requests when it differs from the browser's: on the
    Spark itself, ``http://127.0.0.1:18080/realms/mcp-pel``."""
    timeout: float = 15.0
    _tokens: _Tokens | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self.issuer = _checked(self.issuer)
        self.back_channel = _checked(self.back_channel or self.issuer)

    @property
    def redirect_uri(self) -> str:
        return f"http://127.0.0.1:{self.redirect_port}/callback"

    @property
    def signed_in(self) -> bool:
        return self._tokens is not None

    # --- sign-in -------------------------------------------------------------------------------

    def sign_in(self, open_browser: Callable[[str], Any], wait_seconds: float = 180) -> None:
        """Send the person to the sign-in page and wait for the answer on the loopback address."""
        verifier, state, nonce = _random(48), _random(), _random()
        code = self._listen(
            state, wait_seconds, lambda: open_browser(self._address(verifier, state, nonce))
        )
        answer = self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": verifier,
            }
        )
        claims = _claims(str(answer.get("id_token", "")))
        audience = claims.get("aud")
        if (
            not hmac.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode())
            or self.client_id not in (audience if isinstance(audience, list) else [audience])
            or claims.get("iss") != self.issuer
        ):
            raise SignInRequired("the sign-in answer was not for this request")
        self._keep(answer)

    def _address(self, verifier: str, state: str, nonce: str) -> str:
        return f"{self.issuer}/protocol/openid-connect/auth?" + urlencode(
            {
                "response_type": "code",
                "client_id": self.client_id,
                "redirect_uri": self.redirect_uri,
                "scope": "openid pel-api",
                "state": state,
                "nonce": nonce,
                "code_challenge": challenge(verifier),
                "code_challenge_method": "S256",
            }
        )

    def _listen(self, state: str, wait_seconds: float, start: Callable[[], Any]) -> str:
        """The authorization code, from the one request that carries our ``state``."""
        got: dict[str, str] = {}

        class Callback(http.server.BaseHTTPRequestHandler):
            timeout = 5

            def do_GET(self) -> None:
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                given = query.get("state", [""])[0]
                ours = parts.path == "/callback" and hmac.compare_digest(
                    given.encode(), state.encode()
                )
                if ours:
                    got["code"] = query.get("code", [""])[0]
                    got["error"] = query.get("error", [""])[0]
                text = b"You can close this page and return to the application." if ours else b""
                self.send_response(200 if ours else 404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(text)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(text)

            def log_message(self, *args: Any) -> None:
                """The address holds the code: never log it."""

        with http.server.HTTPServer(("127.0.0.1", self.redirect_port), Callback) as server:
            start()
            deadline = time.monotonic() + wait_seconds
            while not got:
                server.timeout = max(0.0, deadline - time.monotonic())
                if server.timeout == 0.0:
                    raise SignInRequired("nobody signed in in time")
                server.handle_request()
        if not got["code"]:
            raise SignInRequired(got["error"][:60] or "the sign-in was refused")
        return got["code"]

    # --- tokens --------------------------------------------------------------------------------

    def _post(self, endpoint: str, form: dict[str, str]) -> tuple[int, bytes]:
        data = urlencode({**form, "client_id": self.client_id}).encode()
        return _open(
            "POST",
            f"{self.back_channel}/protocol/openid-connect/{endpoint}",
            data,
            {"Content-Type": "application/x-www-form-urlencoded"},
            self.timeout,
        )

    def _token(self, form: dict[str, str]) -> dict[str, Any]:
        status, raw = self._post("token", form)
        answer = _parsed(raw)
        if status != 200 or not isinstance(answer.get("access_token"), str):
            raise SignInRequired("the sign-in service gave no token")
        return answer

    def _keep(self, answer: dict[str, Any]) -> None:
        self._tokens = _Tokens(
            answer["access_token"],
            answer.get("refresh_token"),
            time.monotonic() + float(answer.get("expires_in", 60)),
        )

    def access_token(self, *, refused: str | None = None) -> str:
        """A live access token, renewed shortly before it expires, or when the API ``refused``
        this very one (another thread may have renewed it already)."""
        with self._lock:
            tokens = self._tokens
            if tokens is None:
                raise SignInRequired("sign in first")
            if tokens.access != refused and time.monotonic() < tokens.expires - 20:
                return tokens.access
            try:
                if tokens.refresh is None:
                    raise SignInRequired("the session has ended")
                self._keep(
                    self._token({"grant_type": "refresh_token", "refresh_token": tokens.refresh})
                )
            except SignInRequired:
                self._tokens = None
                raise
            return self._tokens.access

    def sign_out(self) -> None:
        """End the sign-in at the identity provider and forget the tokens, whatever it says."""
        with self._lock:
            tokens, self._tokens = self._tokens, None
        if tokens is None or tokens.refresh is None:
            return
        with contextlib.suppress(Unreachable):  # the tokens are forgotten either way
            self._post("logout", {"refresh_token": tokens.refresh})


@dataclass
class Client:
    """The application API for a signed-in session."""

    api: str
    session: Session
    timeout: float = 30.0

    def __post_init__(self) -> None:
        self.api = _checked(self.api)

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        query: dict[str, str] | None = None,
        key: str | None = None,
    ) -> dict[str, Any]:
        """One call. ``path`` parts from outside must go through ``quote``. ``key`` is an
        idempotency key: with one, a repeat after a lost reply starts nothing new."""
        address = f"{self.api}/{path}" + (f"?{urlencode(query)}" if query else "")
        token = self.session.access_token()
        status, raw = self._send(method, address, body, key, token)
        if status == 401:  # expired early or renewed elsewhere: renew once, then give up
            token = self.session.access_token(refused=token)
            status, raw = self._send(method, address, body, key, token)
            if status == 401:
                self.session.sign_out()
                raise SignInRequired("access was refused: signed out, revoked or not registered")
        answer = _parsed(raw)
        if 200 <= status < 300:
            return answer
        raise Refused(status, str(answer.get("error", "unavailable")), answer.get("review_id"))

    def _send(
        self, method: str, address: str, body: dict[str, Any] | None, key: str | None, token: str
    ) -> tuple[int, bytes]:
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if key is not None:
            headers["Idempotency-Key"] = key
        data = None if body is None else json.dumps(body).encode()
        return _open(method, address, data, headers, self.timeout)

    # --- discovery -----------------------------------------------------------------------------

    def tools(self) -> dict[str, dict[str, Any]]:
        return {t["name"]: t for t in self.request("GET", "capabilities")["tools"]}

    def models(self) -> list[dict[str, Any]]:
        return list(self.request("GET", "models")["models"])

    def call(
        self, tool: str, arguments: dict[str, Any], *, key: str | None = None
    ) -> dict[str, Any]:
        return self.request("POST", f"tools/{quote(tool, safe='')}", arguments, key=key)

    # --- jobs ----------------------------------------------------------------------------------

    def job(self, job_id: str) -> dict[str, Any]:
        return self.request("GET", f"jobs/{quote(job_id, safe='')}")

    def result(self, job_id: str) -> dict[str, Any]:
        return self.request("GET", f"jobs/{quote(job_id, safe='')}/result")

    def cancel(self, job_id: str) -> dict[str, Any]:
        return self.request("POST", f"jobs/{quote(job_id, safe='')}/cancel")

    def wait(self, read: Callable[[], dict[str, Any]], seconds: float = 120) -> dict[str, Any]:
        """Poll ``read`` until its ``state`` is final."""
        final = {"succeeded", "failed", "canceled", "timed_out", "unavailable"}
        deadline, pause = time.monotonic() + seconds, 0.3
        while True:
            now = read()
            if now.get("state") in final:
                return now
            if time.monotonic() > deadline:
                raise TimeoutError(f"still {now.get('state')}")
            time.sleep(pause)
            pause = min(pause * 1.5, 3.0)

    # --- conversations, files, events ----------------------------------------------------------

    def start_conversation(self, title: str) -> str:
        return str(self.request("POST", "conversations", {"title": title})["id"])

    def say(self, conversation: str, text: str, *, mode: str = "text") -> dict[str, Any]:
        """Send a message and wait for its answer. The key makes a repeat safe."""
        sent = self.request(
            "POST",
            f"conversations/{quote(conversation, safe='')}/messages",
            {"body": text, "mode": mode},
            key=_random(16),
        )
        answer = quote(sent["answer"]["id"], safe="")
        return self.wait(lambda: self.request("GET", f"answers/{answer}"))

    def upload(self, content: bytes, media_type: str) -> str:
        stored = self.request(
            "POST",
            "artifacts",
            {"media_type": media_type, "content_base64": base64.b64encode(content).decode()},
        )
        return str(stored["artifact_id"])

    def follow(self, feed: str, after: str = "") -> tuple[list[dict[str, Any]], str]:
        """The next page of ``events`` or ``notifications`` and the cursor to send next time."""
        page = self.request("GET", feed, query={"after": after} if after else None)
        return list(page["items"]), str(page["next"])
