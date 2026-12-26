"""Reviewed bridge files (ADR-0043): ``bridge/servers/<id>.toml``. Any error refuses."""

from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import Field, ValidationError, field_validator, model_validator

from pel_core.schemas import CapabilityDefinition, Contract, ReleaseFormat, SideEffectClass

REPO = Path(__file__).resolve().parents[3]
DEFAULT_DIR = REPO / "bridge" / "servers"
SERVER_MODULE = r"^pel_core\.bridge\.servers\.[a-z][a-z0-9_]{1,40}$"


class BridgeError(ValueError):
    pass


def remote_digest(tool: dict[str, Any]) -> str:
    """The pin of a downstream tool: its name, description and both schemas, canonical JSON."""
    pinned = {k: tool.get(k) for k in ("name", "description", "inputSchema", "outputSchema")}
    canonical = json.dumps(pinned, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _closed(schema: Any, path: str = "$") -> None:
    if isinstance(schema, dict):
        if schema.get("type") == "object" and schema.get("additionalProperties") is not False:
            raise ValueError(f"schema at {path} must set additionalProperties to false")
        for key, value in schema.items():
            _closed(value, f"{path}.{key}")
    elif isinstance(schema, list):
        for index, value in enumerate(schema):
            _closed(value, f"{path}[{index}]")


class BridgedTool(Contract):
    model_config = Contract.model_config | {"strict": False}

    remote: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")]
    """The downstream tool's own name (never shown to callers)."""
    name: Annotated[str, Field(pattern=r"^bridge_[a-z][a-z0-9_]{2,56}$")]
    """MCP-PEL's name for it: always ``bridge_``, so it never shadows a built-in tool."""
    description: Annotated[str, Field(min_length=10, max_length=300)]
    """MCP-PEL's reviewed description; the downstream one is untrusted and never passed on."""
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    output_label: Literal["L0", "L1", "L2"]
    remote_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    """``remote_digest()`` of the downstream definition reviewed; any change refuses calls."""

    @field_validator("input_schema", "output_schema", mode="before")
    @classmethod
    def _json(cls, value: Any) -> Any:
        return json.loads(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def _schemas_closed(self) -> Self:
        for schema in (self.input_schema, self.output_schema):
            if schema.get("type") != "object":
                raise ValueError("bridged schemas describe objects")
            _closed(schema)
        return self

    def capability(self) -> CapabilityDefinition:
        return CapabilityDefinition(
            name=self.name, version="0.1.0", description=self.description,
            input_schema=self.input_schema, output_schema=self.output_schema,
            side_effect=SideEffectClass.NONE, release_formats=frozenset({ReleaseFormat.SUMMARY}),
        )  # fmt: skip


class BridgeServer(Contract):
    model_config = Contract.model_config | {"strict": False}

    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")]
    display_name: Annotated[str, Field(min_length=1, max_length=80)]
    source: Annotated[str, Field(min_length=8, max_length=200)]
    license: Annotated[str, Field(min_length=2, max_length=64)]
    runtime: Literal["python_module"]
    """Only MCP-PEL's own server modules for now; a downloaded server needs its own reviewed
    runtime (a pinned program and digest) and the owner's approval of the download."""
    module: Annotated[str, Field(pattern=SERVER_MODULE)]
    network: Literal["none"] = "none"
    timeout_seconds: Annotated[int, Field(ge=1, le=120)] = 30
    memory_mib: Annotated[int, Field(ge=64, le=4096)] = 512
    tools: Annotated[tuple[BridgedTool, ...], Field(min_length=1, max_length=32)]

    @model_validator(mode="after")
    def _unique(self) -> Self:
        names = [t.name for t in self.tools]
        remotes = [t.remote for t in self.tools]
        if len(set(names)) != len(names) or len(set(remotes)) != len(remotes):
            raise ValueError("duplicate bridged tool")
        return self


def load_server(path: Path) -> BridgeServer:
    try:
        with path.open("rb") as handle:
            server = BridgeServer.model_validate(tomllib.load(handle))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise BridgeError(f"invalid bridge file {path.name}: {type(error).__name__}") from None
    if server.id != path.stem:
        raise BridgeError(f"bridge id does not match file name: {path.name}")
    return server


def load_servers(directory: Path = DEFAULT_DIR) -> dict[str, BridgeServer]:
    servers: dict[str, BridgeServer] = {}
    names: set[str] = set()
    for path in sorted(directory.glob("*.toml")):
        server = load_server(path)
        for tool in server.tools:
            if tool.name in names:
                raise BridgeError(f"bridged tool {tool.name} is defined twice")
            names.add(tool.name)
        servers[server.id] = server
    return servers
