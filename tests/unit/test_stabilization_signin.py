"""A sign-in completes only with an ID token issued for it (stabilization R22).

The nonce was generated, stored and sent to Keycloak, but the ID token that came back was never
looked at, so the nonce protected nothing.
"""

from __future__ import annotations

from typing import Any

import jwt

from pel_core.web.session import OidcClient, SessionStore

KEY = "test-only-signing-key-of-enough-length"  # pragma: allowlist secret


def _store() -> SessionStore:
    oidc = OidcClient(
        client_id="pel-console", client_secret="x",  # noqa: S106
        authorization_endpoint="http://idp/auth",
        token_endpoint="http://127.0.0.1:18080/token",  # noqa: S106
        redirect_uri="http://127.0.0.1/cb",
        scope="pel-console",
    )  # fmt: skip
    return SessionStore(oidc=oidc, verifier=None, resolver=None)  # type: ignore[arg-type]


def _tokens(**id_claims: Any) -> dict[str, Any]:
    claims = {"sub": "user-1", "aud": "pel-console", "nonce": "n-123"} | id_claims
    return {
        "access_token": jwt.encode({"sub": "user-1"}, KEY, algorithm="HS256"),
        "id_token": jwt.encode(claims, KEY, algorithm="HS256"),
    }


def test_the_matching_id_token_is_accepted() -> None:
    assert _store()._id_token_matches(_tokens(), "n-123")


def test_a_wrong_or_missing_nonce_audience_or_subject_is_refused() -> None:
    store = _store()
    assert not store._id_token_matches(_tokens(nonce="n-other"), "n-123")  # replayed sign-in
    assert not store._id_token_matches(_tokens(nonce=None), "n-123")
    assert not store._id_token_matches(_tokens(aud="pel-viewer"), "n-123")  # another client
    assert not store._id_token_matches(_tokens(sub="user-2"), "n-123")  # tokens for others
    no_id = _tokens()
    del no_id["id_token"]
    assert not store._id_token_matches(no_id, "n-123")
    assert not store._id_token_matches({**_tokens(), "id_token": "not-a-jwt"}, "n-123")
