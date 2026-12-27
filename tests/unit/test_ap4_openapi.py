"""AP4 (ADR-0045): the OpenAPI document describes exactly what the server serves, every schema in it
is valid JSON Schema and every reference resolves. (No OpenAPI validator is installed here; the
services test checks real answers against these schemas.)"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from starlette.requests import Request
from starlette.routing import Route

from pel_core.api.app import AppChat, ApplicationApi
from pel_core.api.openapi import NAMES
from pel_core.api.routes import CHAT_ROUTES
from pel_core.applications import KNOWN_GROUPS
from pel_core.scopes import SCOPE_PATTERN
from pel_core.workspace.manager import Refused

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def document() -> dict[str, Any]:
    made: dict[str, Any] = json.loads(
        (ROOT / "docs" / "openapi" / "application-api-v1.json").read_text()
    )
    return made


def test_the_documents_are_current() -> None:
    check = [sys.executable, str(ROOT / "tools" / "api_reference.py"), "--check"]
    ran = subprocess.run(check, capture_output=True, text=True, check=False)  # noqa: S603
    assert ran.returncode == 0, ran.stdout


def test_every_served_route_is_documented_and_nothing_else(document: dict[str, Any]) -> None:
    chat = AppChat(None, None, None, None, None)  # type: ignore[arg-type]
    api = ApplicationApi(None, None, None, chat=chat)  # type: ignore[arg-type]
    served = set()
    for route in api.app(["127.0.0.1"]).routes:
        assert isinstance(route, Route)
        path = re.sub(
            r"\{([a-z_]+)(?::str)?\}", lambda m: "{" + NAMES.get(m[1], m[1]) + "}", route.path
        )
        served |= {(path.removeprefix("/v1"), m) for m in (route.methods or set()) - {"HEAD"}}
    documented = {(path, m.upper()) for path, ops in document["paths"].items() for m in ops}
    assert documented == served


def test_every_schema_is_valid_and_every_reference_resolves(document: dict[str, Any]) -> None:
    schemas = document["components"]["schemas"]
    for name, schema in schemas.items():
        Draft202012Validator.check_schema(schema)
        assert re.fullmatch(r"[A-Za-z0-9._-]+", name)
    found = set(re.findall(r'"\$ref": "([^"]+)"', json.dumps(document)))
    assert found <= {f"#/components/schemas/{name}" for name in schemas}
    names = [op["operationId"] for ops in document["paths"].values() for op in ops.values()]
    assert len(names) == len(set(names))


def test_every_operation_names_its_scope_and_its_refusals(document: dict[str, Any]) -> None:
    for path, ops in document["paths"].items():
        for op in ops.values():
            scope = op["x-pel-scope"]
            if SCOPE_PATTERN.fullmatch(scope):
                assert scope.split(":")[0] in KNOWN_GROUPS, path
            else:
                assert op["operationId"] in {"capabilities", "any_tool", "events",
                                             "notifications", "devices"}  # fmt: skip
            assert {"401", "403", "422", "429", "503"} <= set(op["responses"]), path


def test_only_sending_a_message_takes_an_idempotency_key() -> None:
    assert [r.handler for r in CHAT_ROUTES if r.idempotent_key] == ["send"]
    chat = AppChat(None, None, None, None, None)  # type: ignore[arg-type]

    def request(*header: bytes) -> Request:
        return Request({"type": "http", "headers": [(b"idempotency-key", h) for h in header]})

    assert chat.client_key(request(), "given-key-1") == "given-key-1"
    assert chat.client_key(request(b"header-key-1"), None) == "header-key-1"
    for header, given in ((b"header-key-1", "given-key-1"), (b"short", None)):
        with pytest.raises(Refused):
            chat.client_key(request(header), given)
