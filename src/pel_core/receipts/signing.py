"""Signed release receipts (ADR-0007): Ed25519 over canonical JSON, via ``cryptography``.

A receipt attests that this gateway recorded this decision about a response with this digest,
under this policy, at this time. It does not attest that the computation was right, that the
policy was right, or that the recipient kept the result to itself.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from pel_core.receipts.canonical import CanonicalFormError, canonical_json
from pel_core.secrets import check_owner_only

RECEIPT_FORMAT = "mcp-pel-receipt-v1"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def key_id_for(public_key: Ed25519PublicKey) -> str:
    raw = public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return f"ed25519-{hashlib.sha256(raw).hexdigest()[:16]}"


def response_digest(envelope: Mapping[str, Any]) -> str:
    """Digest of what the caller received, excluding the receipt id that names this receipt."""
    release = dict(envelope["release"])
    release.pop("receipt_id", None)
    covered = {"status": envelope["status"], "result": envelope["result"], "release": release}
    return "sha256:" + hashlib.sha256(canonical_json(covered)).hexdigest()


@dataclass(frozen=True)
class SignedReceipt:
    receipt_id: str
    key_id: str
    body_canonical: str
    signature: str


class ReceiptSigner:
    def __init__(self, private_key: Ed25519PrivateKey) -> None:
        self._key = private_key
        self.public_key = private_key.public_key()
        self.key_id = key_id_for(self.public_key)

    @classmethod
    def ephemeral(cls) -> ReceiptSigner:
        """A throwaway key for test mode. Its receipts cannot be verified after a restart."""
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def from_file(cls, path: Path) -> ReceiptSigner:
        check_owner_only(path)
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(key, Ed25519PrivateKey):
            raise ValueError("receipt key is not an Ed25519 private key")
        return cls(key)

    def sign(self, body: Mapping[str, Any]) -> SignedReceipt:
        if body.get("format") != RECEIPT_FORMAT or body.get("key_id") != self.key_id:
            raise ValueError("receipt body must carry this format and this signer's key id")
        canonical = canonical_json(dict(body))
        return SignedReceipt(
            receipt_id=str(body["receipt_id"]),
            key_id=self.key_id,
            body_canonical=canonical.decode("utf-8"),
            signature=_b64(self._key.sign(canonical)),
        )


def generate_key_file(path: Path) -> str:
    """Create a new owner-only Ed25519 key at ``path`` (never overwrites). Returns the key id."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(pem)
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    path.with_suffix(".pub.pem").write_bytes(public)
    return key_id_for(key.public_key())


def load_public_key(path: Path) -> Ed25519PublicKey:
    key = serialization.load_pem_public_key(path.read_bytes())
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("not an Ed25519 public key")
    return key


@dataclass(frozen=True)
class Verification:
    ok: bool
    problem: str | None = None
    body: dict[str, Any] | None = None


def verify_receipt(
    receipt: SignedReceipt,
    public_keys: Mapping[str, Ed25519PublicKey],
    *,
    envelope: Mapping[str, Any] | None = None,
) -> Verification:
    """Check a receipt's form, key, signature and, if given, the response it claims to cover."""
    try:
        body = json.loads(receipt.body_canonical)
    except ValueError:
        return Verification(False, "body is not JSON")
    if not isinstance(body, dict) or canonical_json(body).decode() != receipt.body_canonical:
        return Verification(False, "body is not in canonical form")
    if body.get("format") != RECEIPT_FORMAT:
        return Verification(False, "unknown receipt format")
    if body.get("receipt_id") != receipt.receipt_id or body.get("key_id") != receipt.key_id:
        return Verification(False, "receipt id or key id does not match the body")
    key = public_keys.get(receipt.key_id)
    if key is None:
        return Verification(False, "unknown signing key")
    try:
        key.verify(_unb64(receipt.signature), receipt.body_canonical.encode("utf-8"))
    except (InvalidSignature, ValueError):
        return Verification(False, "signature does not verify")
    if envelope is not None:
        # The response comes from the caller: any JSON at all, not necessarily a released one.
        release = envelope.get("release")
        if not isinstance(release, dict) or release.get("receipt_id") != receipt.receipt_id:
            return Verification(False, "response names a different receipt")
        try:
            digest = response_digest(envelope)
        except (KeyError, CanonicalFormError):
            digest = None  # not of the released form, so not what was signed
        if digest is None or digest != body.get("response_digest"):
            return Verification(False, "response does not match the signed digest")
    return Verification(True, body=body)
