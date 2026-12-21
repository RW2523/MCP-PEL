"""Fetching the issuer's signing keys. The only outbound HTTP client in ``pel_core``.

It talks to one URL, derived from the configured issuer at start-up, and nothing a request
contains can change that URL. Keys are cached; an unknown key id triggers at most one refresh per
minute, so a flood of tokens with invented key ids cannot turn into a flood of fetches.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

import httpx2
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from jwt import PyJWK

REFRESH_INTERVAL_SECONDS = 60.0


class IssuerKeys:
    def __init__(
        self,
        issuer: str,
        *,
        fetch: Callable[[str], dict[str, object]] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = issuer.rstrip("/") + "/protocol/openid-connect/certs"
        self._fetch = fetch or _http_get_json
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._keys: dict[str, RSAPublicKey] = {}
        self._last_refresh: float | None = None

    @property
    def url(self) -> str:
        return self._url

    def refresh(self) -> int:
        """Fetch the key set now. Returns the number of usable signing keys."""
        document = self._fetch(self._url)
        keys: dict[str, RSAPublicKey] = {}
        entries = document.get("keys")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                if entry.get("kty") != "RSA" or entry.get("use") != "sig":
                    continue
                if entry.get("alg") not in (None, "RS256") or not isinstance(entry.get("kid"), str):
                    continue
                key = PyJWK(entry, algorithm="RS256").key
                if isinstance(key, RSAPublicKey) and key.key_size >= 2048:
                    keys[entry["kid"]] = key
        with self._lock:
            self._keys = keys
            self._last_refresh = self._monotonic()
        return len(keys)

    def usable(self) -> bool:
        """At least one signing key is held (readiness; makes no network call)."""
        with self._lock:
            return bool(self._keys)

    def signing_key(self, kid: str) -> RSAPublicKey | None:
        with self._lock:
            key = self._keys.get(kid)
            due = (
                self._last_refresh is None
                or self._monotonic() - self._last_refresh >= REFRESH_INTERVAL_SECONDS
            )
        if not due:
            return key
        # Due: refresh even for a key we know, so a key the issuer has withdrawn stops being
        # accepted within one interval (audit D8; before, only an unknown key id refreshed).
        try:
            self.refresh()
        except Exception:
            with self._lock:
                self._last_refresh = self._monotonic()
            return key  # issuer unreachable: keep what it last published, never add to it
        with self._lock:
            return self._keys.get(kid)


def _http_get_json(url: str) -> dict[str, object]:
    with httpx2.Client(timeout=5.0, follow_redirects=False) as http:
        response = http.get(url, headers={"Accept": "application/json"})
        response.raise_for_status()
        document = response.json()
    if not isinstance(document, dict):
        raise ValueError("key set is not a JSON object")
    return document
