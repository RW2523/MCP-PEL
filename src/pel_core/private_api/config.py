"""Reviewed files of private applications (ADR-0052): ``private_apis/<id>.toml``.

A file names one application on 127.0.0.1, its actions, who may use it, and exactly which fields of
its answers may be shown. Any error refuses the start. A caller names an application and an action,
never an address, a path, a header or a credential.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from urllib.parse import quote, urlencode

from pydantic import Field, StringConstraints, ValidationError, model_validator

from pel_core.schemas import Contract
from pel_core.schemas._base import sha256_hex, stable_json
from pel_core.structured import SchemaRefused, read_schema

REPO = Path(__file__).resolve().parents[3]
DEFAULT_DIR = REPO / "private_apis"
RESERVED_PORTS = frozenset({
    8765, 8766, 9466,  # MCP-PEL's gateway, console and measurements
    54329, 5432, 6333, 6334, 18080,  # its database, vector store and sign-in
    11434, 11435, 8000, 8188, 8355,  # model servers and ComfyUI
    9090, 3000, 6443, 2375, 2376,  # monitoring, K3s and Docker
})  # fmt: skip
"""Never a private application: a model runtime, a control service or a store reached this way
would go round their own gates."""
SCALARS = frozenset({"string", "integer", "number", "boolean"})
_PLACE = re.compile(r"\{([a-z][a-z0-9_]{0,40})\}")
_BASE = re.compile(r"^http://127\.0\.0\.1:([1-9][0-9]{3,4})$")
Role = Literal["financial_analyst", "employee", "hr_admin", "developer"]


class PrivateApiError(ValueError):
    pass


def _types(schema: dict[str, Any]) -> set[str]:
    given = schema["type"]
    return {given} if isinstance(given, str) else set(given)


class Credential(Contract):
    """Where the application's own key is kept. The key itself is never in a reviewed file."""

    model_config = Contract.model_config | {"strict": False}

    file: Annotated[str, Field(pattern=r"^private_api_[a-z0-9_]{1,40}$")]
    """A file in the owner-only secrets folder. The prefix keeps every other secret out of reach."""
    header: Annotated[str, Field(pattern=r"^(Authorization|X-[A-Za-z0-9-]{1,40})$")] = (
        "Authorization"
    )
    scheme: Literal["Bearer", "Token", "none"] = "Bearer"

    def headers(self, key: str) -> dict[str, str]:
        if not re.fullmatch(r"[\x21-\x7e]{8,4096}", key):
            raise PrivateApiError("the credential is not one line of plain characters")
        return {self.header: key if self.scheme == "none" else f"{self.scheme} {key}"}


class Action(Contract):
    model_config = Contract.model_config | {"strict": False}

    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")]
    description: Annotated[str, Field(min_length=10, max_length=300)]
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: Annotated[str, StringConstraints(pattern=r"^(/[A-Za-z0-9_.~{}-]+)+/?$", max_length=200)]
    effect: Literal["read", "write"]
    """``read`` runs at once. ``write`` stops for the owner's approval of exactly this call."""
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    """An answer that is a list is read as ``{"items": [...]}``."""

    @model_validator(mode="before")
    @classmethod
    def _schemas(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        read = dict(data)
        for name in ("input_schema", "output_schema"):
            try:
                read[name] = read_schema(str(read.get(name, "")))
            except SchemaRefused as refused:
                raise ValueError(f"{name}: {refused}") from None
        return read

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.effect == "read" and self.method != "GET":
            raise ValueError("only a GET may be called a read")
        if any(part in (".", "..") for part in self.path.split("/")):
            raise ValueError("path")
        places = _PLACE.findall(self.path)
        if _PLACE.sub("x", self.path).count("{") or len(set(places)) != len(places):
            raise ValueError("path places")
        asked = self.input_schema["properties"]
        if not set(places) <= set(self.input_schema["required"]):
            raise ValueError("every place in the path is a required parameter")
        for name, schema in asked.items():
            if name in places and _types(schema) - {"string", "integer"}:
                raise ValueError("a place in the path is text or a whole number")
            if self.method in ("GET", "DELETE") and _types(schema) - SCALARS:
                raise ValueError("a GET or DELETE takes single values only")
            if "string" in _types(schema) and "maxLength" not in schema and "enum" not in schema:
                raise ValueError("a text parameter has a longest length")
        return self

    def target(self, parameters: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        """The path with its query, and the JSON body: built here, from checked values only."""
        left = dict(parameters)
        path = self.path
        for place in _PLACE.findall(self.path):
            value = str(left.pop(place))
            if not value or value in (".", "..") or not value.isprintable():
                raise PrivateApiError("bad_parameter")
            path = path.replace(f"{{{place}}}", quote(value, safe=""))
        if self.method in ("GET", "DELETE"):
            query = urlencode({k: _word(v) for k, v in sorted(left.items())}, quote_via=quote)
            return (f"{path}?{query}" if query else path), None
        return path, left


def _word(value: Any) -> str:
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


class PrivateApi(Contract):
    model_config = Contract.model_config | {"strict": False}

    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")]
    version: Annotated[int, Field(ge=1)]
    display_name: Annotated[str, Field(min_length=1, max_length=80)]
    description: Annotated[str, Field(min_length=10, max_length=300)]
    base_url: Annotated[str, Field(pattern=_BASE.pattern)]
    roles: Annotated[tuple[Role, ...], Field(min_length=1, max_length=4)]
    """Who may use it, besides the policy: both must allow a call."""
    label: Literal["L0", "L1", "L2"]
    """The label of its answers. Nothing above L2 may be reached this way."""
    timeout_seconds: Annotated[int, Field(ge=1, le=60)] = 20
    credential: Credential | None = None
    actions: Annotated[tuple[Action, ...], Field(min_length=1, max_length=40)]

    @model_validator(mode="after")
    def _own_port_and_names(self) -> Self:
        if not 1024 <= self.port <= 65535 or self.port in RESERVED_PORTS:
            raise ValueError("this port is not a private application's")
        if len({a.id for a in self.actions}) != len(self.actions):
            raise ValueError("an action is listed twice")
        return self

    @property
    def port(self) -> int:
        return int(self.base_url.rsplit(":", 1)[1])

    @property
    def digest(self) -> str:
        """An approval holds for this exact reviewed file."""
        return str(sha256_hex(stable_json(self.model_dump(mode="json"))))

    def action(self, action_id: str) -> Action | None:
        return next((a for a in self.actions if a.id == action_id), None)


def load_api(path: Path, taken: frozenset[int] = frozenset()) -> PrivateApi:
    try:
        with path.open("rb") as handle:
            api = PrivateApi.model_validate(tomllib.load(handle))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise PrivateApiError(
            f"invalid private API file {path.name}: {type(error).__name__}"
        ) from None
    if api.id != path.stem:
        raise PrivateApiError(f"private API id does not match file name: {path.name}")
    if api.port in taken:
        raise PrivateApiError(f"{path.name} names a port of MCP-PEL itself")
    return api


def load_apis(
    directory: Path = DEFAULT_DIR, taken: frozenset[int] = frozenset()
) -> dict[str, PrivateApi]:
    return {a.id: a for a in (load_api(p, taken) for p in sorted(directory.glob("*.toml")))}


def only_declared(schema: dict[str, Any], value: Any) -> tuple[Any, bool]:
    """The value with every field left out that the reviewed schema does not name, and whether any
    was: an application may answer more than a person was meant to see."""
    if isinstance(value, dict) and "properties" in schema:
        kept: dict[str, Any] = {}
        left_out = False
        for name, item in value.items():
            if name in schema["properties"]:
                kept[name], more = only_declared(schema["properties"][name], item)
                left_out |= more
            else:
                left_out = True
        return kept, left_out
    if isinstance(value, list) and "items" in schema:
        items = [only_declared(schema["items"], item) for item in value]
        return [i for i, _ in items], any(more for _, more in items)
    return value, False


def canonical(parameters: dict[str, Any]) -> str:
    return json.dumps(parameters, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
