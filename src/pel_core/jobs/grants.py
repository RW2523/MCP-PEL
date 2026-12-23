"""Execution grants (P3.3, blueprint 12.2): the only thing that lets a worker run a job attempt.

At every claim, including retries, the controller re-establishes the job owner's identity from the
registry and asks the policy engine again. Only then does it sign a short-lived grant bound to the
job, the attempt, the capability, the exact request and the owner. The worker verifies the grant
before calling any handler. It never receives the caller's token.

The signing key is generated in memory when the gateway starts and is never written anywhere:
grants live for minutes and are re-issued at each claim, so a restart simply invalidates them.
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from pel_core.clock import Clock
from pel_core.jobs.store import Job
from pel_core.policy import PolicyEngine
from pel_core.receipts import canonical_json, key_id_for
from pel_core.schemas import TrustedContext

GRANT_FORMAT = "mcp-pel-exec-grant-v1"
MAX_GRANT_LIFETIME = timedelta(minutes=10)


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@dataclass(frozen=True)
class SignedGrant:
    grant_id: str
    key_id: str
    body_canonical: str
    signature: str


class OwnerResolver(Protocol):
    def resolve_job_owner(
        self,
        *,
        user_id: str,
        tenant_id: str,
        agent_id: str | None,
        client_id: str,
        grant_id: str | None,
        job_id: str,
        until: datetime,
    ) -> TrustedContext | None: ...


class GrantIssuer:
    def __init__(
        self,
        *,
        owners: OwnerResolver,
        policy: PolicyEngine,
        clock: Clock,
        policy_names: Mapping[str, str],
    ) -> None:
        """``policy_names`` maps an internal job capability to the public capability whose
        policy governs it (for example ``mock_long_task`` -> ``submit_mock_task``)."""
        self._owners = owners
        self._policy = policy
        self._clock = clock
        self._policy_names = dict(policy_names)
        self._key = Ed25519PrivateKey.generate()
        self.public_key = self._key.public_key()
        self.key_id = key_id_for(self.public_key)

    def issue(self, job: Job, lease: timedelta) -> SignedGrant | None:
        """Reauthorize the attempt now and sign a grant for it, or return None."""
        public_name = self._policy_names.get(job.capability)
        if public_name is None:
            return None
        owner = self._owners.resolve_job_owner(
            user_id=job.user_id,
            tenant_id=job.tenant_id,
            agent_id=job.agent_id,
            client_id=job.client_id,
            grant_id=job.grant_id,
            job_id=job.id,
            until=job.deadline,
        )
        if owner is None:
            return None
        decision = self._policy.allow_execution(owner, public_name)
        if not decision.allowed:
            return None
        # Every job capability creates private state (a job, its result, possibly an artifact or
        # an index entry), so each attempt also needs write authority, re-checked now (R05).
        if not self._policy.authorize_effect(owner, public_name).allowed:
            return None
        now = self._clock()
        expires = min(now + min(lease, MAX_GRANT_LIFETIME), job.deadline, owner.expires_at)
        if expires <= now:
            return None
        body: dict[str, Any] = {
            "format": GRANT_FORMAT,
            "grant_id": f"xg-{uuid.uuid4().hex}",
            "key_id": self.key_id,
            "job_id": job.id,
            "attempt": job.attempts,
            "capability": job.capability,
            "request_digest": job.request_digest,
            "tenant_id": job.tenant_id,
            "user_id": job.user_id,
            "agent_id": job.agent_id,
            "policy_id": decision.policy_id,
            "policy_version": decision.policy_version,
            "issued_at": _iso(now),
            "expires_at": _iso(expires),
        }
        canonical = canonical_json(body)
        return SignedGrant(
            grant_id=body["grant_id"],
            key_id=self.key_id,
            body_canonical=canonical.decode("utf-8"),
            signature=_b64(self._key.sign(canonical)),
        )


class GrantVerifier:
    """Worker side. Accepts a grant only for exactly this job attempt, unexpired, well signed."""

    def __init__(self, public_keys: Mapping[str, Ed25519PublicKey], clock: Clock) -> None:
        self._keys = dict(public_keys)
        self._clock = clock

    def signed_body(self, grant: SignedGrant | None) -> dict[str, Any] | None:
        """The grant's body if its signature, format, ids and time window are valid; None
        otherwise. Used where the job row is not at hand (a confined adapter step checks the
        grant it was given before it does anything; final stabilization)."""
        if grant is None:
            return None
        key = self._keys.get(grant.key_id)
        if key is None:
            return None
        try:
            key.verify(_unb64(grant.signature), grant.body_canonical.encode("utf-8"))
            body = json.loads(grant.body_canonical)
        except (InvalidSignature, ValueError):
            return None
        if not isinstance(body, dict) or canonical_json(body).decode() != grant.body_canonical:
            return None
        if (body.get("format"), body.get("grant_id"), body.get("key_id")) != (
            GRANT_FORMAT,
            grant.grant_id,
            grant.key_id,
        ):
            return None
        now = _iso(self._clock())
        issued, expires = body.get("issued_at"), body.get("expires_at")
        if not (isinstance(issued, str) and isinstance(expires, str) and issued <= now < expires):
            return None
        return body

    def verify(self, grant: SignedGrant | None, job: Job) -> bool:
        if grant is None:
            return False
        key = self._keys.get(grant.key_id)
        if key is None:
            return False
        try:
            key.verify(_unb64(grant.signature), grant.body_canonical.encode("utf-8"))
            body = json.loads(grant.body_canonical)
        except (InvalidSignature, ValueError):
            return False
        if not isinstance(body, dict) or canonical_json(body).decode() != grant.body_canonical:
            return False
        expected = {
            "format": GRANT_FORMAT,
            "grant_id": grant.grant_id,
            "key_id": grant.key_id,
            "job_id": job.id,
            "attempt": job.attempts,
            "capability": job.capability,
            "request_digest": job.request_digest,
            "tenant_id": job.tenant_id,
            "user_id": job.user_id,
            "agent_id": job.agent_id,
        }
        if any(body.get(name) != value for name, value in expected.items()):
            return False
        now = _iso(self._clock())
        issued, expires = body.get("issued_at"), body.get("expires_at")
        return isinstance(issued, str) and isinstance(expires, str) and issued <= now < expires
