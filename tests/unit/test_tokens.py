"""JWT validation, offline, with locally generated keys. Every rejection path is exercised."""

from __future__ import annotations

import base64
import json
import re
from datetime import timedelta
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey, RSAPublicKey

from pel_core.identity.jwks import IssuerKeys
from pel_core.identity.tokens import JwtVerifier, opaque_session_id

ISSUER = "http://127.0.0.1:18080/realms/mcp-pel"
AUDIENCE = "http://127.0.0.1:8765/mcp"


@pytest.fixture(scope="module")
def key() -> RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="module")
def other_key() -> RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class Keys:
    def __init__(self, keys: dict[str, RSAPublicKey]) -> None:
        self.keys = keys

    def signing_key(self, kid: str) -> RSAPublicKey | None:
        return self.keys.get(kid)


@pytest.fixture
def verifier(key: RSAPrivateKey, clock: Any) -> JwtVerifier:
    return JwtVerifier(
        issuer=ISSUER, audience=AUDIENCE, keys=Keys({"k1": key.public_key()}), clock=clock
    )


def claims(clock: Any, **overrides: Any) -> dict[str, Any]:
    now = int(clock().timestamp())
    base = {
        "iss": ISSUER,
        "sub": "subject-1",
        "aud": [AUDIENCE, "account"],
        "azp": "pel-test-runner",
        "typ": "Bearer",
        "scope": "openid mcp-pel profile",
        "iat": now,
        "exp": now + 300,
        "jti": "token-1",
        "sid": "session-1",
    }
    base.update(overrides)
    return {k: v for k, v in base.items() if v is not None}


def sign(payload: dict[str, Any], key: Any, **header: Any) -> str:
    headers = {"kid": "k1", **header}
    return jwt.encode(payload, key, algorithm=headers.pop("alg", "RS256"), headers=headers)


def test_a_good_token_verifies(verifier: JwtVerifier, key: RSAPrivateKey, clock: Any) -> None:
    verified = verifier.verify(sign(claims(clock), key))
    assert verified is not None
    assert (verified.subject, verified.client_id) == ("subject-1", "pel-test-runner")
    assert verified.session_id == opaque_session_id(ISSUER, "session-1")
    assert verified.expires_at - verified.issued_at == timedelta(seconds=300)


def test_service_account_tokens_use_jti_as_session(
    verifier: JwtVerifier, key: RSAPrivateKey, clock: Any
) -> None:
    verified = verifier.verify(sign(claims(clock, sid=None), key))
    assert verified is not None
    assert verified.session_id == opaque_session_id(ISSUER, "token-1")


@pytest.mark.parametrize("sid", ["-aB3_xyz", "_Zq-0", "a" * 200, "x/y?z"])
def test_any_issuer_session_id_becomes_a_safe_identifier(
    verifier: JwtVerifier, key: RSAPrivateKey, clock: Any, context_fields: dict[str, Any], sid: str
) -> None:
    """Keycloak session ids are base64url and can start with '-' or '_' (seen 2026-12-20)."""
    from pel_core.schemas import TrustedContext

    verified = verifier.verify(sign(claims(clock, sid=sid), key))
    assert verified is not None
    assert re.fullmatch(r"sess-[0-9a-f]{32}", verified.session_id)
    TrustedContext(**{**context_fields, "session_id": verified.session_id})


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "http://127.0.0.1:18080/realms/mcp-pel-other"},
        {"iss": ISSUER + "/"},
        {"aud": "account"},
        {"aud": [AUDIENCE + "/other"]},
        {"typ": "ID"},
        {"typ": "Refresh"},
        {"scope": "openid profile"},
        {"scope": "mcp-pel-admin"},
        {"azp": None},
        {"jti": None},
        {"sub": None},
        {"sub": ""},
        {"azp": 5},
    ],
)
def test_claim_problems_are_rejected(
    verifier: JwtVerifier, key: RSAPrivateKey, clock: Any, overrides: dict[str, Any]
) -> None:
    assert verifier.verify(sign(claims(clock, **overrides), key)) is None


def test_time_checks_use_the_injected_clock(
    verifier: JwtVerifier, key: RSAPrivateKey, clock: Any
) -> None:
    token = sign(claims(clock), key)
    clock.advance(seconds=299)
    assert verifier.verify(token) is not None
    clock.advance(seconds=1)
    assert verifier.verify(token) is None


@pytest.mark.parametrize(
    "shift",
    [
        {"iat": 60},  # issued in the future
        {"nbf": 60},  # not yet valid
        {"exp": 16 * 60},  # lifetime over 15 minutes
        {"exp": 0},  # already expired
    ],
)
def test_bad_time_claims_are_rejected(
    verifier: JwtVerifier, key: RSAPrivateKey, clock: Any, shift: dict[str, int]
) -> None:
    now = int(clock().timestamp())
    payload = claims(clock, **{name: now + delta for name, delta in shift.items()})
    assert verifier.verify(sign(payload, key)) is None


def test_wrong_key_unknown_kid_and_missing_kid_are_rejected(
    verifier: JwtVerifier, key: RSAPrivateKey, other_key: RSAPrivateKey, clock: Any
) -> None:
    assert verifier.verify(sign(claims(clock), other_key)) is None
    assert verifier.verify(sign(claims(clock), key, kid="k2")) is None
    unsigned_kid = jwt.encode(claims(clock), key, algorithm="RS256")
    assert verifier.verify(unsigned_kid) is None


def test_algorithm_confusion_is_rejected(
    verifier: JwtVerifier, key: RSAPrivateKey, clock: Any
) -> None:
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "kid": "k1"}).encode()).rstrip(
        b"="
    )
    body = base64.urlsafe_b64encode(json.dumps(claims(clock)).encode()).rstrip(b"=")
    none_token = f"{header.decode()}.{body.decode()}."
    assert verifier.verify(none_token) is None
    ec_key = ec.generate_private_key(ec.SECP256R1())
    assert verifier.verify(sign(claims(clock), ec_key, alg="ES256")) is None
    assert verifier.verify(sign(claims(clock), key, alg="PS256")) is None
    with pytest.raises(jwt.exceptions.InvalidKeyError):
        jwt.encode(claims(clock), public_pem, algorithm="HS256")


@pytest.mark.parametrize(
    "extra", [{"jku": "http://evil.invalid/keys"}, {"x5u": "http://e"}, {"crit": ["exp"]}]
)
def test_headers_that_point_at_other_keys_are_rejected(
    verifier: JwtVerifier, key: RSAPrivateKey, clock: Any, extra: dict[str, Any]
) -> None:
    assert verifier.verify(sign(claims(clock), key, **extra)) is None


@pytest.mark.parametrize(
    "token", ["", "a.b", "a.b.c.d", "x" * 9000, "not a token", "\x00.\x00.\x00"]
)
def test_malformed_tokens_are_rejected(verifier: JwtVerifier, token: str) -> None:
    assert verifier.verify(token) is None


def test_tampered_payload_is_rejected(
    verifier: JwtVerifier, key: RSAPrivateKey, clock: Any
) -> None:
    head, _, signature = sign(claims(clock), key).split(".")
    forged = base64.urlsafe_b64encode(json.dumps(claims(clock, sub="admin")).encode()).rstrip(b"=")
    assert verifier.verify(f"{head}.{forged.decode()}.{signature}") is None


# --- the issuer key fetcher ---------------------------------------------------


def _jwk(public: RSAPublicKey, kid: str, **extra: Any) -> dict[str, Any]:
    document = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(public))
    return {**document, "kid": kid, "use": "sig", "alg": "RS256", **extra}


def test_only_rsa_signing_keys_are_kept(key: RSAPrivateKey, other_key: RSAPrivateKey) -> None:
    document: dict[str, object] = {
        "keys": [
            _jwk(key.public_key(), "sig-1"),
            _jwk(other_key.public_key(), "enc-1", use="enc", alg="RSA-OAEP"),
            {
                k: v
                for k, v in _jwk(other_key.public_key(), "enc-2", use="enc").items()
                if k != "alg"
            },
            {"kty": "oct", "kid": "sym", "k": "c2VjcmV0", "use": "sig"},
            _jwk(other_key.public_key(), "ps-1", alg="PS256"),
            "garbage",
        ]
    }
    keys = IssuerKeys(ISSUER, fetch=lambda url: document)
    assert keys.url == ISSUER + "/protocol/openid-connect/certs"
    assert keys.refresh() == 1
    assert keys.signing_key("sig-1") is not None
    for kid in ("enc-1", "enc-2", "sym", "ps-1", "missing"):
        assert keys.signing_key(kid) is None


def test_unknown_key_ids_refresh_at_most_once_a_minute(key: RSAPrivateKey) -> None:
    calls: list[str] = []
    now = [1000.0]

    def fetch(url: str) -> dict[str, object]:
        calls.append(url)
        return {"keys": [_jwk(key.public_key(), "sig-1")]}

    keys = IssuerKeys(ISSUER, fetch=fetch, monotonic=lambda: now[0])
    keys.refresh()
    for _ in range(100):
        assert keys.signing_key("invented") is None
    assert len(calls) == 1
    now[0] += 61
    keys.signing_key("invented")
    assert len(calls) == 2


def test_a_fetch_failure_means_no_key_not_an_exception(key: RSAPrivateKey) -> None:
    def fail(url: str) -> dict[str, object]:
        raise OSError("issuer down")

    assert IssuerKeys(ISSUER, fetch=fail).signing_key("sig-1") is None


def test_a_withdrawn_key_stops_being_accepted_within_a_minute(key: RSAPrivateKey) -> None:
    """Audit D8: a key the issuer removed stayed accepted as long as tokens kept using it,
    because only an unknown key id triggered a refresh."""
    published: dict[str, object] = {"keys": [_jwk(key.public_key(), "sig-1")]}
    now = [1000.0]
    keys = IssuerKeys(ISSUER, fetch=lambda url: published, monotonic=lambda: now[0])
    keys.refresh()
    assert keys.signing_key("sig-1") is not None
    published = {"keys": []}  # the issuer rotated the key out
    now[0] += 30
    assert keys.signing_key("sig-1") is not None  # within the interval: no refetch yet
    now[0] += 31
    assert keys.signing_key("sig-1") is None  # refreshed, and the withdrawn key is gone


def test_an_unreachable_issuer_keeps_the_last_published_keys(key: RSAPrivateKey) -> None:
    up = [True]
    now = [1000.0]

    def fetch(url: str) -> dict[str, object]:
        if not up[0]:
            raise OSError("issuer down")
        return {"keys": [_jwk(key.public_key(), "sig-1")]}

    keys = IssuerKeys(ISSUER, fetch=fetch, monotonic=lambda: now[0])
    keys.refresh()
    up[0] = False
    now[0] += 120
    assert keys.signing_key("sig-1") is not None  # never adds a key; keeps the known one
    assert keys.signing_key("other") is None
