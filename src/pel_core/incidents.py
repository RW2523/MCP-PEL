"""Severe violations: fail closed, a non-sensitive reason, an administrator alert, quarantine
(blueprint threat model; final stabilization).

What counts as severe here is what no correct run produces:

- ``forged_or_expired_grant``: a confined adapter step was handed a grant that is not a valid,
  current grant for its application;
- ``confinement_failed``: a confined step or sandbox could not confine itself (it never runs
  unconfined);
- ``output_schema_violation``: a tool produced a result that breaks its own declared schema (a
  defect or a compromised backend; the result is withheld);
- ``egress_refused``: an outbound request named an unknown destination, resolved to an address
  that is not public, or was redirected away from its destination (SSRF-shaped).

Ordinary refusals (a policy denial, a revoked grant, an approval still needed) are not incidents.

An incident is recorded with codes only (kind, capability, job, tenant, reason), never content.
If it belongs to a job, the job is quarantined: it fails with ``quarantined`` and no result, and
every artifact it stored is withheld from all readers. The operator console raises a critical
alert for any incident in the last 24 hours and lists them; ``/metrics`` counts them.
"""

from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import Engine, text

from pel_core.clock import Clock

_logger = logging.getLogger("pel.incidents")

Kind = Literal["forged_or_expired_grant", "confinement_failed", "output_schema_violation",
               "egress_refused", "bridge_tool_changed"]  # fmt: skip
SEVERE_EGRESS = frozenset({"unknown_destination", "address_refused", "redirect_refused"})
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_JOB = re.compile(r"^job-[0-9a-f]{32}$")


class SecurityIncident(Exception):
    """Raised where a severe violation is found; the worker quarantines the job it belongs to."""

    def __init__(self, kind: Kind, reason: str) -> None:
        super().__init__(kind)
        self.kind: Kind = kind
        self.reason = reason if _CODE.fullmatch(reason) else "severe"


@dataclass
class Incidents:
    engine: Engine
    clock: Clock

    def record(self, kind: Kind, reason: str, *, capability: str | None = None,
               job_id: str | None = None, tenant_id: str | None = None) -> str:  # fmt: skip
        """Record one incident and, for a job, quarantine it. Never raises: recording must not
        turn a fail-closed refusal into a crash."""
        incident = f"inc-{secrets.token_hex(16)}"
        job = job_id if job_id and _JOB.fullmatch(job_id) else None
        try:
            with self.engine.begin() as db:
                db.execute(text(
                    "INSERT INTO pel.security_incidents (id, at, kind, capability, job_id, "
                    "tenant_id, reason, quarantined) VALUES (:id, :at, :k, :c, :j, :t, :r, :q)"
                ), {"id": incident, "at": self.clock(), "k": kind,
                    "c": capability if capability and _CODE.fullmatch(capability) else None,
                    "j": job, "t": tenant_id, "r": reason if _CODE.fullmatch(reason) else "severe",
                    "q": job is not None})  # fmt: skip
                if job is not None:
                    db.execute(text(
                        "UPDATE pel.artifacts SET quarantined_at = :at WHERE job_id = :j "
                        "AND quarantined_at IS NULL"), {"at": self.clock(), "j": job})  # fmt: skip
                    # A finished job's stored result is erased too: it can never be fetched.
                    db.execute(text(
                        "UPDATE pel.jobs SET result = NULL, error_code = 'quarantined', "
                        "purged_at = :at WHERE id = :j AND result IS NOT NULL"),
                        {"at": self.clock(), "j": job})  # fmt: skip
        except Exception as error:
            _logger.error("could not record incident %s: %s", kind, type(error).__name__)
            return incident
        _logger.warning("security incident %s (%s) capability=%s job=%s", kind, reason,
                        capability, job)  # fmt: skip
        return incident
