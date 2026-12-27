"""Owner-registered applications (AP1, ADR-0045): the registry side of ``pelctl`` app commands.

An application is a client of kind ``application`` in the person's tenant, with its own device id
and the ``external_safe`` recipient profile, and the tool-group scopes the owner allows it. A
person signs in through it (Keycloak, PKCE); the gateway then lets it reach only what both the
person and these scopes permit. Only ``pel_migrator`` runs these functions (``pelctl``); revoking
an application is final, like revoking a device.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, Engine, text

from pel_core.catalog import SCOPE_GROUPS
from pel_core.clock import utc_now
from pel_core.scopes import API_SCOPE_GROUPS, SCOPE_PATTERN

APP_CLIENT = re.compile(r"^pel-app-[a-z0-9][a-z0-9-]{0,39}$")
"""Application client ids: ``pel-app-`` and a short name (also the Keycloak client id)."""
KNOWN_GROUPS = frozenset(SCOPE_GROUPS.values()) | frozenset(API_SCOPE_GROUPS)


@dataclass(frozen=True)
class Application:
    client_id: str
    tenant_id: str
    device_id: str
    revoked_at: datetime | None
    scopes: tuple[str, ...]


def checked_scopes(scopes: Iterable[str]) -> tuple[str, ...]:
    """The scopes, sorted and unique, or ValueError naming the first that is not allowed."""
    chosen = sorted(set(scopes))
    for scope in chosen:
        if not SCOPE_PATTERN.fullmatch(scope) or scope.split(":", 1)[0] not in KNOWN_GROUPS:
            raise ValueError(f"unknown scope {scope!r}: use <group>:read or <group>:write with "
                             f"a group from: {', '.join(sorted(KNOWN_GROUPS))}")  # fmt: skip
    return tuple(chosen)


def register_app(engine: Engine, client_id: str, tenant_id: str, scopes: Iterable[str]) -> None:
    """Register a new application client with its scopes. Refuses an id already in use."""
    if not APP_CLIENT.fullmatch(client_id):
        raise ValueError("an application id is pel-app- and up to 40 lowercase letters, digits "
                         "or hyphens")  # fmt: skip
    allowed = checked_scopes(scopes)
    with engine.begin() as db:
        tenant = db.execute(
            text("SELECT active FROM pel.tenants WHERE id = :t"), {"t": tenant_id}
        ).scalar()
        if not tenant:
            raise ValueError("no active tenant with that id")
        taken = db.execute(
            text("SELECT 1 FROM pel.clients WHERE client_id = :c"), {"c": client_id}
        ).first()
        if taken is not None:
            raise ValueError("that client id is already registered")
        db.execute(
            text("INSERT INTO pel.clients (client_id, tenant_id, kind, device_id, enrolled, "
                 "recipient_profile) VALUES (:c, :t, 'application', :d, true, 'external_safe')"),
            {"c": client_id, "t": tenant_id, "d": f"app-{client_id.removeprefix('pel-app-')}"},
        )  # fmt: skip
        _write_scopes(db, client_id, allowed)


def set_app_scopes(engine: Engine, client_id: str, scopes: Iterable[str]) -> tuple[str, ...]:
    """Replace a live application's scopes; the next request already uses the new set."""
    allowed = checked_scopes(scopes)
    with engine.begin() as db:
        live = db.execute(
            text("SELECT 1 FROM pel.clients WHERE client_id = :c AND kind = 'application' "
                 "AND revoked_at IS NULL FOR UPDATE"), {"c": client_id},
        ).first()  # fmt: skip
        if live is None:
            raise ValueError("no live application with that id")
        db.execute(text("DELETE FROM pel.application_scopes WHERE client_id = :c"),
                   {"c": client_id})  # fmt: skip
        _write_scopes(db, client_id, allowed)
    return allowed


def revoke_app(engine: Engine, client_id: str) -> bool:
    """Revoke an application now (final). True if it was live."""
    with engine.begin() as db:
        return bool(
            db.execute(
                text("UPDATE pel.clients SET revoked_at = :now WHERE client_id = :c "
                     "AND kind = 'application' AND revoked_at IS NULL"),
                {"c": client_id, "now": utc_now()},
            ).rowcount
        )  # fmt: skip


def list_apps(engine: Engine) -> list[Application]:
    with engine.connect() as db:
        rows = db.execute(
            text("SELECT c.client_id, c.tenant_id, c.device_id, c.revoked_at, "
                 "coalesce(array_agg(s.scope ORDER BY s.scope) FILTER (WHERE s.scope IS NOT NULL), "
                 "'{}') AS scopes FROM pel.clients AS c LEFT JOIN pel.application_scopes AS s "
                 "ON s.client_id = c.client_id WHERE c.kind = 'application' "
                 "GROUP BY c.client_id ORDER BY c.client_id")
        ).all()  # fmt: skip
    return [Application(r.client_id, r.tenant_id, r.device_id, r.revoked_at, tuple(r.scopes))
            for r in rows]  # fmt: skip


def _write_scopes(db: Connection, client_id: str, scopes: tuple[str, ...]) -> None:
    for scope in scopes:
        db.execute(
            text("INSERT INTO pel.application_scopes (client_id, scope) VALUES (:c, :s)"),
            {"c": client_id, "s": scope},
        )
