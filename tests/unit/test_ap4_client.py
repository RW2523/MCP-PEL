"""AP4 (ADR-0045): the sample client keeps tokens safe. Against a small loopback server standing in
for the identity provider and the API (the real ones: console/tests/sample-client.spec.ts)."""

from __future__ import annotations

import base64
import http.server
import json
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples" / "application_client"))

from pel_client import (  # type: ignore[import-not-found]
    Client,
    Refused,
    Session,
    SignInRequired,
    challenge,
)

PORT = 8913


class Stub:
    """Answers scripted per path; remembers what it was sent."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, str], str]] = []
        self.valid = "access-1"
        self.issued = 1
        self.refresh_ok = True
        self.nonce = ""
        self.redirect_to: str | None = None
        stub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_one(self) -> None:
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length).decode()
                stub.seen.append((self.path, dict(self.headers), body))
                status, answer, extra = stub.answer(self.path, dict(self.headers), body)
                raw = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                for name, value in extra.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = handle_one

            def log_message(self, *args: Any) -> None:
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(
        self, path: str, headers: dict[str, str], body: str
    ) -> tuple[int, Any, dict[str, str]]:
        if path.endswith("/token"):
            form = {k: v[0] for k, v in parse_qs(body).items()}
            if form["grant_type"] == "refresh_token" and not self.refresh_ok:
                return 400, {"error": "invalid_grant"}, {}
            self.issued += 1
            self.valid = f"access-{self.issued}"
            claims = {"nonce": self.nonce, "aud": "pel-app-x", "iss": f"{self.base}/realm"}
            payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
            return 200, {"access_token": self.valid, "refresh_token": f"refresh-{self.issued}",
                         "expires_in": 300, "id_token": f"h.{payload}.s"}, {}  # fmt: skip
        if path.endswith("/logout"):
            return 204, {}, {}
        if self.redirect_to is not None:
            return 302, {}, {"Location": self.redirect_to}
        if headers.get("Authorization") != f"Bearer {self.valid}":
            return 401, {"error": "sign_in_required"}, {}
        if path.endswith("/jobs"):
            return 200, {"jobs": []}, {}
        return 403, {"error": "approval_required", "review_id": "apr-1"}, {}


@pytest.fixture
def stub() -> Iterator[Stub]:
    made = Stub()
    yield made
    made.server.shutdown()
    made.server.server_close()


def signed_in(stub: Stub, **changes: Any) -> Client:
    session = Session(f"{stub.base}/realm", "pel-app-x", PORT)

    def browser(url: str) -> None:
        asked = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert asked["code_challenge_method"] == "S256"
        assert asked["scope"] == "openid pel-api"
        stub.nonce = changes.get("nonce", asked["nonce"])
        back = asked["redirect_uri"]
        states = [*changes.get("states", []), asked["state"]]

        def answer() -> None:
            for state in states:
                try:
                    urllib.request.urlopen(  # noqa: S310 - the client's own loopback listener
                        f"{back}?code=c0de&state={state}", timeout=5
                    ).close()
                except urllib.error.HTTPError as error:
                    error.close()

        threading.Thread(target=answer, daemon=True).start()

    session.sign_in(browser, wait_seconds=10)
    return Client(f"{stub.base}/api/v1", session)


def test_sign_in_ignores_a_foreign_state_and_proves_its_verifier(stub: Stub) -> None:
    client = signed_in(stub, states=["wrong", ""])
    form = {k: v[0] for k, v in parse_qs(stub.seen[0][2]).items()}
    assert form["code"] == "c0de"
    assert len(form["code_verifier"]) >= 43
    assert "client_secret" not in form
    assert client.request("GET", "jobs") == {"jobs": []}


def test_a_sign_in_answer_for_another_request_is_refused(stub: Stub) -> None:
    with pytest.raises(SignInRequired):
        signed_in(stub, nonce="someone-elses")


def test_pkce_matches_the_rfc_example() -> None:
    """RFC 7636 appendix B, a published example."""
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"  # pragma: allowlist secret
    expected = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"  # pragma: allowlist secret
    assert challenge(verifier) == expected


def test_a_refused_token_is_renewed_once_and_then_the_person_must_sign_in(stub: Stub) -> None:
    client = signed_in(stub)
    stub.valid = "something-else"  # the API no longer takes the first token
    assert client.request("GET", "jobs") == {"jobs": []}  # renewed, repeated, answered
    stub.valid, stub.refresh_ok = "something-else", False
    with pytest.raises(SignInRequired):
        client.request("GET", "jobs")
    assert not client.session.signed_in
    before = len(stub.seen)
    with pytest.raises(SignInRequired):
        client.request("GET", "jobs")
    assert len(stub.seen) == before  # nothing is sent without a session


def test_a_redirect_never_carries_the_token_elsewhere(stub: Stub) -> None:
    other = Stub()
    try:
        client = signed_in(stub)
        stub.redirect_to = f"{other.base}/api/v1/jobs"
        with pytest.raises(Refused) as refused:
            client.request("GET", "jobs")
        assert refused.value.status == 302
        assert other.seen == []
    finally:
        other.server.shutdown()
        other.server.server_close()


def test_no_proxy_from_the_environment_sees_the_token(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = Stub()
    monkeypatch.setenv("http_proxy", proxy.base)
    monkeypatch.delenv("no_proxy", raising=False)
    try:
        session = Session(f"{stub.base}/realm", "pel-app-x", PORT)
        session._keep({"access_token": stub.valid, "expires_in": 300})
        assert Client(f"{stub.base}/api/v1", session).request("GET", "jobs") == {"jobs": []}
        assert proxy.seen == []
    finally:
        proxy.server.shutdown()
        proxy.server.server_close()


def test_tokens_are_never_shown_and_errors_carry_codes_only(stub: Stub) -> None:
    client = signed_in(stub)
    assert "access-" not in repr(client)
    assert "refresh-" not in repr(client.session)
    with pytest.raises(Refused) as refused:
        client.request("GET", "approvals")
    assert (refused.value.code, refused.value.review_id) == ("approval_required", "apr-1")
    assert "access-" not in str(refused.value)
    client.session.sign_out()
    assert stub.seen[-1][0].endswith("/logout")
    assert not client.session.signed_in


@pytest.mark.parametrize("url", [
    "http://spark.example/api/v1", "ftp://127.0.0.1/x", "file:///etc/passwd",
    "https://user@spark.example/", "https://spark.example/?a=1",
])  # fmt: skip
def test_only_https_or_this_machine(url: str) -> None:
    with pytest.raises(ValueError, match=r"address|https"):
        Session(url, "pel-app-x")
