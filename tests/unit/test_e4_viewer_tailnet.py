"""The managed viewer on two addresses (E4, ADR-0024; owner decision 2026-12-22): loopback as
before, and the tailnet name over https for the Mac's camera. Each address has its own redirect
URI, allowed Origin, cookie flags and sessions."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlparse

from starlette.requests import Request

from pel_core.web.session import OidcClient, Session, SessionStore
from pel_core.web.signin import HostSignIn, SignIn

TAILNET = "spark-3300.example.ts.net"


def signin_at(origin: str, secure: bool) -> SignIn:
    oidc = OidcClient(
        client_id="pel-viewer", client_secret="x",  # noqa: S106
        authorization_endpoint="https://idp.example/auth",
        token_endpoint="http://127.0.0.1:18080/token",  # noqa: S106
        redirect_uri=f"{origin}/viewer/auth/callback", scope="pel-viewer",
    )  # fmt: skip
    store = SessionStore(oidc=oidc, verifier=None, resolver=None)  # type: ignore[arg-type]
    return SignIn(sessions=store, session_cookie="pel_viewer_session",
                  state_cookie="pel_viewer_state", prefix="/viewer", origin=origin,
                  secure_cookies=secure)  # fmt: skip


def viewer() -> HostSignIn:
    loopback = signin_at("http://127.0.0.1:8765", secure=False)
    return HostSignIn(
        sessions=loopback.sessions, session_cookie="pel_viewer_session",
        state_cookie="pel_viewer_state", prefix="/viewer", origin=loopback.origin,
        public=signin_at(f"https://{TAILNET}", secure=True), public_host=TAILNET,
    )  # fmt: skip


def request(host: str, **headers: str) -> Request:
    raw = [(b"host", host.encode())] + [(k.encode(), v.encode()) for k, v in headers.items()]
    scope: dict[str, Any] = {"type": "http", "method": "GET", "path": "/viewer/auth/login",
                             "headers": raw, "query_string": b""}  # fmt: skip
    return Request(scope)


def redirect_of(response: Any) -> str:
    return str(parse_qs(urlparse(response.headers["location"]).query)["redirect_uri"][0])


def test_each_address_signs_in_with_its_own_redirect_and_cookie_flags() -> None:
    signin = viewer()
    local = signin.login(request("127.0.0.1:8765"))
    assert redirect_of(local) == "http://127.0.0.1:8765/viewer/auth/callback"
    assert "secure" not in local.headers["set-cookie"].lower()
    remote = signin.login(request(TAILNET))
    assert redirect_of(remote) == f"https://{TAILNET}/viewer/auth/callback"
    assert "secure" in remote.headers["set-cookie"].lower()
    # Any other Host falls back to loopback's redirect, which Keycloak sends only to loopback.
    assert redirect_of(signin.login(request("evil.example"))).startswith("http://127.0.0.1:8765/")


def test_writes_need_the_origin_of_the_address_used() -> None:
    signin = viewer()
    session = Session(id="s", csrf="c", access_token="a", refresh_token=None,  # noqa: S106
                      access_expires=0, created=0, last_seen=0)  # fmt: skip
    tailnet = request(TAILNET, origin=f"https://{TAILNET}", **{"x-pel-csrf": "c"})
    assert signin.writes_ok(tailnet, session)
    cross = request(TAILNET, origin="http://127.0.0.1:8765", **{"x-pel-csrf": "c"})
    assert not signin.writes_ok(cross, session)
    local = request("127.0.0.1:8765", origin="http://127.0.0.1:8765", **{"x-pel-csrf": "c"})
    assert signin.writes_ok(local, session)


def test_a_session_from_one_address_is_unknown_on_the_other() -> None:
    signin = viewer()
    assert signin.public is not None
    assert signin.public.sessions is not signin.sessions
    remote = request(TAILNET, cookie="pel_viewer_session=does-not-exist")
    assert signin.identify(remote) is None


def test_without_a_tailnet_name_the_viewer_stays_on_loopback() -> None:
    loopback = signin_at("http://127.0.0.1:8765", secure=False)
    signin = HostSignIn(sessions=loopback.sessions, session_cookie="pel_viewer_session",
                        state_cookie="pel_viewer_state", prefix="/viewer",
                        origin=loopback.origin)  # fmt: skip
    assert redirect_of(signin.login(request(TAILNET))).startswith("http://127.0.0.1:8765/")
