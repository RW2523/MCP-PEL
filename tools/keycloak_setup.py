"""Create the MCP-PEL development realm in the local Keycloak, idempotently.

Synthetic identities only. Everything secret it creates (user passwords, client secrets) goes to
~/.config/mcp-pel/secrets/dev-identities.json (mode 600) and is never printed.

Realm ``mcp-pel``:
  - access tokens live 5 minutes;
  - client scope ``mcp-pel`` adds the gateway's resource URI to ``aud`` and ``mcp-pel`` to
    ``scope``; only clients that carry it can produce a token the gateway accepts;
  - ``pel-device-mac-1``: public client, authorization code with PKCE S256, for a real MCP host;
  - ``pel-test-runner``: confidential, password grant, for automated tests with synthetic users
    only. Password grant is deprecated in OAuth 2.1; it is used here because tests cannot click
    through a browser. It is enrolled as a device so the tests exercise the real token path;
  - ``pel-test-runner-b``: the same, enrolled as a device of tenant B;
  - ``pel-unenrolled``: same as the test runner, registered but not enrolled in the gateway;
  - ``pel-no-audience``: issues tokens without the ``mcp-pel`` scope (wrong audience);
  - ``pel-agent-ext-1``: service account (client credentials) for a delegated external agent;
  - ``pel-console`` and ``pel-viewer`` (P8): confidential, authorization code with PKCE S256, for
    the operator console and the managed viewer in a browser. Their own client scopes add their
    own audience (``pel-console``, ``pel-viewer``), never the gateway's;
  - ``pel-console-test`` and ``pel-viewer-test``: the same scopes, password grant, for automated
    tests of those APIs without a browser;
  - ``pel-workspace`` and ``pel-workspace-test`` (W1, ADR-0035): the same for the workspace, with
    its own audience and scope ``pel-workspace``;
  - client scope ``pel-api`` (AP1, ADR-0045) adds the application API's resource URI to ``aud``
    and ``pel-api`` to ``scope``; MCP never accepts it. ``pel-app-test``: confidential, password
    grant, ``pel-api`` only, for automated tests of the API.

``keycloak_setup.py app <pel-app-...> --redirect <address> [--redirect ...]`` creates the public
sign-in client (authorization code with PKCE S256, scope ``pel-api`` only) of an application the
owner registered with ``pelctl add-app``.
Realm ``mcp-pel-other``: an unrelated issuer, for wrong-issuer tests.
"""

from __future__ import annotations

import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2

from pel_core.settings import Settings

_SETTINGS = Settings.from_operator_file()
BASE = "http://127.0.0.1:18080"
"""Admin API and token endpoint, always over loopback."""
REALM = "mcp-pel"
OTHER_REALM = "mcp-pel-other"
RESOURCE = _SETTINGS.resource_url
API_RESOURCE = _SETTINGS.api_resource_url
"""The application API's resource URI: the audience the pel-api scope adds (ADR-0045)."""
"""The gateway's public resource URI: the audience the mcp-pel scope adds to tokens."""
PUBLIC_BASE = str(_SETTINGS.issuer_url).rstrip("/").rsplit("/realms/", 1)[0]
"""Keycloak's public base URL (its hostname setting); tokens carry this issuer."""
SECRETS_DIR = Path.home() / ".config" / "mcp-pel" / "secrets"
OUTPUT = SECRETS_DIR / "dev-identities.json"

USERS = ("analyst-a", "analyst-b", "employee-a", "hr-admin-a", "analyst-a-unenrolled", "operator-a")
CONSOLE_URL = f"http://127.0.0.1:{_SETTINGS.console_port}"
VIEWER_URL = f"http://127.0.0.1:{_SETTINGS.port}/viewer"
WORKSPACE_URL = f"http://127.0.0.1:{_SETTINGS.port}/workspace"
_PUBLIC = str(_SETTINGS.effective_public_url).rstrip("/")
_TAILNET = _SETTINGS.effective_public_url.scheme == "https"
WEB_APPS: dict[str, list[str]] = {
    "pel-console": [CONSOLE_URL],  # loopback only (ADR-0018)
    "pel-viewer": [VIEWER_URL] + ([f"{_PUBLIC}/viewer"] if _TAILNET else []),
    "pel-workspace": [WORKSPACE_URL] + ([f"{_PUBLIC}/workspace"] if _TAILNET else []),
}
"""Browser clients and their base URLs. The viewer (owner decision 2026-12-22, ADR-0024) and the
workspace (W1, ADR-0035) are also on the tailnet name when the gateway has an https public URL;
the console never is."""
CONFIDENTIAL_CLIENTS = {
    "pel-test-runner": {"direct": True, "audience": True, "service_account": False},
    "pel-test-runner-b": {"direct": True, "audience": True, "service_account": False},
    "pel-unenrolled": {"direct": True, "audience": True, "service_account": False},
    "pel-no-audience": {"direct": True, "audience": False, "service_account": False},
    "pel-agent-ext-1": {"direct": False, "audience": True, "service_account": True},
    "pel-app-test": {"direct": True, "audience": False, "service_account": False, "api": True},
}


def _admin_token(http: httpx2.Client) -> str:
    env = dict(
        line.split("=", 1)
        for line in (SECRETS_DIR / "keycloak.env").read_text().splitlines()
        if "=" in line
    )
    response = http.post(
        f"{BASE}/realms/master/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": env["KC_BOOTSTRAP_ADMIN_USERNAME"],
            "password": env["KC_BOOTSTRAP_ADMIN_PASSWORD"],
        },
    )
    response.raise_for_status()
    return str(response.json()["access_token"])


class Admin:
    def __init__(self, http: httpx2.Client) -> None:
        self.http = http
        self.http.headers["Authorization"] = f"Bearer {_admin_token(http)}"

    def get(self, path: str, **params: Any) -> Any:
        response = self.http.get(f"{BASE}/admin/realms{path}", params=params)
        response.raise_for_status()
        return response.json()

    def post(self, path: str, body: Any, *, ok_if_exists: bool = True) -> None:
        response = self.http.post(f"{BASE}/admin/realms{path}", json=body)
        if response.status_code == 409 and ok_if_exists:
            return
        response.raise_for_status()

    def put(self, path: str, body: Any) -> None:
        self.http.put(f"{BASE}/admin/realms{path}", json=body).raise_for_status()


def _write_secret(name: str, value: str) -> None:
    """One owner-only secret file (mode 600), replaced atomically."""
    tmp = SECRETS_DIR / f".{name}.tmp"
    descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(value)
    tmp.replace(SECRETS_DIR / name)


def _realm(admin: Admin, name: str) -> None:
    admin.http.post(
        f"{BASE}/admin/realms",
        json={
            "realm": name,
            "enabled": True,
            "sslRequired": "external",
            "registrationAllowed": False,
            "accessTokenLifespan": 300,
            "ssoSessionMaxLifespan": 3600,
            "bruteForceProtected": True,
            "eventsEnabled": True,
            "adminEventsEnabled": True,
        },
    ).status_code in (201, 409) or sys.exit(f"could not create realm {name}")


def _audience_scope(admin: Admin) -> str:
    admin.post(
        f"/{REALM}/client-scopes",
        {
            "name": "mcp-pel",
            "protocol": "openid-connect",
            "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "true"},
            "protocolMappers": [
                {
                    "name": "mcp-pel-gateway-audience",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-audience-mapper",
                    "config": {
                        "included.custom.audience": RESOURCE,
                        "access.token.claim": "true",
                        "id.token.claim": "false",
                        "introspection.token.claim": "true",
                    },
                }
            ],
        },
    )
    scope_id = next(s["id"] for s in admin.get(f"/{REALM}/client-scopes") if s["name"] == "mcp-pel")
    for mapper in admin.get(f"/{REALM}/client-scopes/{scope_id}/protocol-mappers/models"):
        if mapper["name"] == "mcp-pel-gateway-audience" and (
            mapper["config"].get("included.custom.audience") != RESOURCE
        ):
            mapper["config"]["included.custom.audience"] = RESOURCE
            admin.put(
                f"/{REALM}/client-scopes/{scope_id}/protocol-mappers/models/{mapper['id']}", mapper
            )
    return str(scope_id)


def _api_scope(admin: Admin) -> str:
    """The ``pel-api`` client scope: the application API's audience, never the gateway's."""
    admin.post(
        f"/{REALM}/client-scopes",
        {
            "name": "pel-api",
            "protocol": "openid-connect",
            "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "true"},
            "protocolMappers": [
                {
                    "name": "pel-api-audience",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-audience-mapper",
                    "config": {
                        "included.custom.audience": API_RESOURCE,
                        "access.token.claim": "true",
                        "id.token.claim": "false",
                        "introspection.token.claim": "true",
                    },
                }
            ],
        },
    )
    scope_id = next(s["id"] for s in admin.get(f"/{REALM}/client-scopes") if s["name"] == "pel-api")
    for mapper in admin.get(f"/{REALM}/client-scopes/{scope_id}/protocol-mappers/models"):
        if mapper["name"] == "pel-api-audience" and (
            mapper["config"].get("included.custom.audience") != API_RESOURCE
        ):
            mapper["config"]["included.custom.audience"] = API_RESOURCE
            admin.put(
                f"/{REALM}/client-scopes/{scope_id}/protocol-mappers/models/{mapper['id']}", mapper
            )
    return str(scope_id)


def app_client(client_id: str, redirects: list[str]) -> int:
    """The public sign-in client of an owner-registered application (ADR-0045)."""
    from pel_core.applications import APP_CLIENT

    if not APP_CLIENT.fullmatch(client_id) or client_id == "pel-app-test":
        sys.exit("an application id is pel-app-<name>, registered first with pelctl add-app")
    for redirect in redirects:
        parts = urlsplit(redirect)
        loopback = parts.scheme == "http" and parts.hostname in {"127.0.0.1", "localhost"}
        custom = parts.scheme not in {"http", "https", ""} and "." in parts.scheme
        if not (loopback or custom) or "*" in redirect:
            sys.exit(
                "a redirect is a loopback address (http://127.0.0.1:<port>/...) or a "
                "reverse-domain app scheme (com.example.app:/callback), without wildcards"
            )
    with httpx2.Client(timeout=30) as http:
        admin = Admin(http)
        api_scope = _api_scope(admin)
        body = {
            "publicClient": True,
            "standardFlowEnabled": True,
            "directAccessGrantsEnabled": False,
            "serviceAccountsEnabled": False,
            "implicitFlowEnabled": False,
            "redirectUris": redirects,
            "webOrigins": [],
            "attributes": {"pkce.code.challenge.method": "S256"},
        }
        internal = _client(admin, REALM, client_id, body)
        current = admin.get(f"/{REALM}/clients/{internal}")
        admin.put(f"/{REALM}/clients/{internal}", {**current, **body})
        for scope in admin.get(f"/{REALM}/clients/{internal}/default-client-scopes"):
            if scope["name"] in {"mcp-pel", "pel-console", "pel-viewer", "pel-workspace"}:
                admin.http.delete(f"{BASE}/admin/realms/{REALM}/clients/{internal}/"
                                  f"default-client-scopes/{scope['id']}")  # fmt: skip
        admin.put(f"/{REALM}/clients/{internal}/default-client-scopes/{api_scope}", {})
    print(f"{client_id}: public client with PKCE, scope pel-api, {len(redirects)} redirect(s)")
    return 0


def _web_scope(admin: Admin, name: str) -> str:
    """A client scope that adds ``name`` as the audience and as a scope, for one web app."""
    admin.post(
        f"/{REALM}/client-scopes",
        {
            "name": name,
            "protocol": "openid-connect",
            "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "false"},
            "protocolMappers": [
                {
                    "name": f"{name}-audience",
                    "protocol": "openid-connect",
                    "protocolMapper": "oidc-audience-mapper",
                    "config": {
                        "included.client.audience": name,
                        "access.token.claim": "true",
                        "id.token.claim": "false",
                        "introspection.token.claim": "true",
                    },
                }
            ],
        },
    )
    return str(next(s["id"] for s in admin.get(f"/{REALM}/client-scopes") if s["name"] == name))


def _client(admin: Admin, realm: str, client_id: str, body: dict[str, Any]) -> str:
    admin.post(f"/{realm}/clients", {"clientId": client_id, "protocol": "openid-connect", **body})
    return str(admin.get(f"/{realm}/clients", clientId=client_id)[0]["id"])


def _client_secret(admin: Admin, realm: str, internal_id: str) -> str:
    return str(admin.get(f"/{realm}/clients/{internal_id}/client-secret")["value"])


def _user(admin: Admin, realm: str, username: str, password: str) -> str:
    admin.post(
        f"/{realm}/users",
        {
            "username": username,
            "enabled": True,
            "emailVerified": True,
            "email": f"{username}@synthetic.invalid",
            "firstName": "Synthetic",
            "lastName": username,
        },
    )
    user_id = str(admin.get(f"/{realm}/users", username=username, exact="true")[0]["id"])
    admin.put(
        f"/{realm}/users/{user_id}/reset-password",
        {"type": "password", "value": password, "temporary": False},
    )
    return user_id


def _origin(base: str) -> str:
    """scheme://host[:port] of a web app's base URL (its path dropped)."""
    parts = urlsplit(base)
    return f"{parts.scheme}://{parts.netloc}"


def main() -> int:
    previous: dict[str, Any] = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {}
    passwords: dict[str, str] = previous.get("passwords", {})
    with httpx2.Client(timeout=30) as http:
        admin = Admin(http)
        _realm(admin, REALM)
        _realm(admin, OTHER_REALM)
        scope_id = _audience_scope(admin)
        api_scope_id = _api_scope(admin)

        clients: dict[str, dict[str, str]] = {}
        device = _client(
            admin,
            REALM,
            "pel-device-mac-1",
            {
                "publicClient": True,
                "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False,
                "serviceAccountsEnabled": False,
                "redirectUris": ["http://127.0.0.1/*", "http://localhost/*"],
                "attributes": {"pkce.code.challenge.method": "S256"},
            },
        )
        admin.put(f"/{REALM}/clients/{device}/default-client-scopes/{scope_id}", {})
        clients["pel-device-mac-1"] = {"secret": ""}

        for client_id, spec in CONFIDENTIAL_CLIENTS.items():
            internal = _client(
                admin,
                REALM,
                client_id,
                {
                    "publicClient": False,
                    "standardFlowEnabled": False,
                    "directAccessGrantsEnabled": spec["direct"],
                    "serviceAccountsEnabled": spec["service_account"],
                },
            )
            if spec["audience"]:
                admin.put(f"/{REALM}/clients/{internal}/default-client-scopes/{scope_id}", {})
            if spec.get("api"):
                admin.put(f"/{REALM}/clients/{internal}/default-client-scopes/{api_scope_id}", {})
            entry = {"secret": _client_secret(admin, REALM, internal)}
            if spec["service_account"]:
                entry["subject"] = str(
                    admin.get(f"/{REALM}/clients/{internal}/service-account-user")["id"]
                )
            clients[client_id] = entry

        for app, bases in WEB_APPS.items():
            # The audience mapper names the browser client itself, so it must exist first.
            body = {
                "publicClient": False,
                "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False,
                "serviceAccountsEnabled": False,
                "redirectUris": [f"{base}/auth/callback" for base in bases],
                "webOrigins": [_origin(base) for base in bases],
                "attributes": {
                    "pkce.code.challenge.method": "S256",
                    "post.logout.redirect.uris": "##".join(f"{base}/" for base in bases),
                },
            }
            internal = _client(admin, REALM, app, body)
            # An existing client keeps its secret; only its addresses are brought up to date.
            current = admin.get(f"/{REALM}/clients/{internal}")
            admin.put(f"/{REALM}/clients/{internal}", {
                **current, **body, "attributes": {**current.get("attributes", {}),
                                                   **body["attributes"]},
            })  # fmt: skip
            web_scope = _web_scope(admin, app)
            admin.put(f"/{REALM}/clients/{internal}/default-client-scopes/{web_scope}", {})
            clients[app] = {"secret": _client_secret(admin, REALM, internal)}
            _write_secret(f"oidc-{app}", clients[app]["secret"])  # read by that app alone
            tester = _client(
                admin,
                REALM,
                f"{app}-test",
                {
                    "publicClient": False,
                    "standardFlowEnabled": False,
                    "directAccessGrantsEnabled": True,
                    "serviceAccountsEnabled": False,
                },
            )
            admin.put(f"/{REALM}/clients/{tester}/default-client-scopes/{web_scope}", {})
            clients[f"{app}-test"] = {"secret": _client_secret(admin, REALM, tester)}

        other = _client(
            admin,
            OTHER_REALM,
            "pel-test-runner",
            {
                "publicClient": False,
                "standardFlowEnabled": False,
                "directAccessGrantsEnabled": True,
            },
        )
        other_secret = _client_secret(admin, OTHER_REALM, other)

        subjects: dict[str, str] = {}
        for username in USERS:
            passwords.setdefault(username, secrets.token_urlsafe(24))
            subjects[username] = _user(admin, REALM, username, passwords[username])
        passwords.setdefault("other:analyst-a", secrets.token_urlsafe(24))
        other_subject = _user(admin, OTHER_REALM, "analyst-a", passwords["other:analyst-a"])

    record = {
        "issuer": f"{PUBLIC_BASE}/realms/{REALM}",
        "other_issuer": f"{PUBLIC_BASE}/realms/{OTHER_REALM}",
        "resource": RESOURCE,
        "token_endpoint": f"{BASE}/realms/{REALM}/protocol/openid-connect/token",
        "other_token_endpoint": f"{BASE}/realms/{OTHER_REALM}/protocol/openid-connect/token",
        "subjects": subjects,
        "other_subject": other_subject,
        "passwords": passwords,
        "clients": clients,
        "other_client_secret": other_secret,
    }
    tmp = OUTPUT.with_suffix(".tmp")
    descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        json.dump(record, handle, indent=2)
    tmp.replace(OUTPUT)
    print(
        f"realm {REALM} ready: {len(subjects)} synthetic users, {len(clients)} clients; "
        f"identities written to {OUTPUT}"
    )
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "app":
        import argparse

        parser = argparse.ArgumentParser(prog="keycloak_setup.py app")
        parser.add_argument("client_id")
        parser.add_argument("--redirect", action="append", required=True)
        options = parser.parse_args(sys.argv[2:])
        sys.exit(app_client(options.client_id, options.redirect))
    sys.exit(main())
