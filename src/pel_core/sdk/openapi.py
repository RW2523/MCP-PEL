"""OpenAPI importer (D1; owner decision 2026-12-26): drafts only, local applications only.

It reads one OpenAPI 3.0 or 3.1 document from a file (JSON, or YAML when PyYAML is installed),
never from the network, and writes a draft to ``adapters/drafts/<id>/``: the scaffold's manifest,
adapter skeleton and test, plus ``operations.toml`` with one entry per operation. Every
operation starts ``enabled = false``; nothing is registered, permitted or exposed. A person
reviews each one before activation (ADR-0040), and the importer never widens a permission.

What it refuses: a base URL other than ``http://127.0.0.1:<port>``, a ``$ref`` outside the
document, a document over 2 MiB, nesting deeper than eight levels. An operation it cannot type
closely (free-form objects, ``oneOf``/``anyOf``, binary bodies, non-JSON responses) is kept with
``importable = false`` and a reason, so the reviewer sees it but it can never be enabled as is.
"""

from __future__ import annotations

import importlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pel_core.sdk.kit import loopback_url

MAX_SPEC_BYTES = 2 * 1024 * 1024
MAX_DEPTH = 8
MAX_OPERATIONS = 200
METHODS = ("get", "post", "put", "patch", "delete")
_NAME = re.compile(r"[^a-z0-9]+")
_PATH = re.compile(r"^/[A-Za-z0-9/_.{}-]{0,255}$")


class SpecRefused(ValueError):
    """The document cannot be imported at all."""


class NotRepresentable(ValueError):
    """One schema cannot be typed closely enough."""


@dataclass
class Operation:
    name: str
    method: str
    path: str
    summary: str
    input_schema: dict[str, Any] | None
    output_schema: dict[str, Any] | None
    side_effect: str
    destructive: bool
    importable: bool
    reason: str = ""


@dataclass
class ImportResult:
    title: str
    version: str
    operations: list[Operation] = field(default_factory=list)


def load_spec(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    if len(data) > MAX_SPEC_BYTES:
        raise SpecRefused("the document is over 2 MiB")
    if path.suffix.lower() == ".json":
        document = json.loads(data)
    elif path.suffix.lower() in (".yaml", ".yml"):
        try:
            yaml = importlib.import_module("yaml")
        except ImportError:
            raise SpecRefused("YAML needs PyYAML; give the JSON form instead") from None
        document = yaml.safe_load(data)  # safe_load: plain data only, never objects
    else:
        raise SpecRefused("give a .json, .yaml or .yml file")
    if not isinstance(document, dict) or not str(document.get("openapi", "")).startswith("3."):
        raise SpecRefused("not an OpenAPI 3 document")
    return document


def _resolve(document: dict[str, Any], schema: Any, depth: int) -> Any:
    if depth > MAX_DEPTH:
        raise NotRepresentable("nested too deeply")
    if isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise SpecRefused("a $ref outside the document")  # never fetched
        target: Any = document
        for part in ref[2:].split("/"):
            if not isinstance(target, dict) or part not in target:
                raise NotRepresentable("a $ref that does not resolve")
            target = target[part]
        return _resolve(document, target, depth + 1)
    return schema


def closed_schema(document: dict[str, Any], schema: Any, depth: int = 0) -> dict[str, Any]:
    """A bounded, closed JSON Schema for MCP-PEL, or NotRepresentable."""
    schema = _resolve(document, schema, depth)
    if not isinstance(schema, dict):
        raise NotRepresentable("not a schema")
    for word in ("oneOf", "anyOf", "allOf", "not", "patternProperties"):
        if word in schema:
            raise NotRepresentable(f"uses {word}")
    kind = schema.get("type")
    if kind == "object":
        properties = schema.get("properties")
        if not isinstance(properties, dict) or not properties or schema.get("additionalProperties"):
            raise NotRepresentable("a free-form object")
        required = [r for r in schema.get("required", []) if r in properties]
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                _field(name): closed_schema(document, value, depth + 1)
                for name, value in list(properties.items())[:64]
            },
            "required": [_field(r) for r in required],
        }
    if kind == "array":
        return {"type": "array", "maxItems": min(int(schema.get("maxItems", 100)), 1000),
                "items": closed_schema(document, schema.get("items"), depth + 1)}  # fmt: skip
    if kind == "string":
        if schema.get("format") == "binary":
            raise NotRepresentable("binary content")
        limit = min(int(schema.get("maxLength", 4000)), 20_000)
        out: dict[str, Any] = {"type": "string", "maxLength": limit}
        if isinstance(schema.get("enum"), list):
            out["enum"] = [str(v)[:200] for v in schema["enum"][:64]]
        return out
    if kind in ("integer", "number"):
        out = {"type": kind}
        for bound in ("minimum", "maximum"):
            if isinstance(schema.get(bound), int | float):
                out[bound] = schema[bound]
        return out
    if kind == "boolean":
        return {"type": "boolean"}
    raise NotRepresentable(f"type {kind!r}")


def _field(name: str) -> str:
    cleaned = _NAME.sub("_", str(name).lower()).strip("_")[:63]
    if not cleaned or not cleaned[0].isalpha():
        raise NotRepresentable("a field name that cannot be a tool argument")
    return cleaned


def _operation(document: dict[str, Any], path: str, method: str, spec: dict[str, Any]) -> Operation:
    raw = spec.get("operationId") or f"{method}_{path}"
    name = _NAME.sub("_", str(raw).lower()).strip("_")[:63] or f"{method}_operation"
    if not name[0].isalpha():
        name = f"op_{name}"[:63]
    summary = str(spec.get("summary") or spec.get("description") or "")[:200]
    operation = Operation(
        name=name, method=method.upper(), path=path, summary=summary, input_schema=None,
        output_schema=None, side_effect="none" if method == "get" else "private_write",
        destructive=method == "delete", importable=False,
    )  # fmt: skip
    try:
        if not _PATH.match(path):
            raise NotRepresentable("an unusual path")
        properties: dict[str, Any] = {}
        required: list[str] = []
        for parameter in spec.get("parameters", []):
            parameter = _resolve(document, parameter, 0)
            if parameter.get("in") not in ("path", "query"):
                raise NotRepresentable(f"a {parameter.get('in')} parameter")
            key = _field(parameter["name"])
            properties[key] = closed_schema(document, parameter.get("schema"))
            if parameter.get("required") or parameter.get("in") == "path":
                required.append(key)
        body = (spec.get("requestBody") or {}).get("content", {})
        if body:
            if "application/json" not in body:
                raise NotRepresentable("a body that is not JSON")
            schema = closed_schema(document, body["application/json"].get("schema"))
            for key, value in schema["properties"].items():
                if key in properties:
                    raise NotRepresentable("a body field that repeats a parameter")
                properties[key] = value
            required += schema["required"]
        operation.input_schema = {
            "type": "object", "additionalProperties": False,
            "properties": properties, "required": sorted(set(required)),
        }  # fmt: skip
        responses = spec.get("responses", {})
        ok = _resolve(document, responses.get("200") or responses.get("201") or {}, 0)
        content = ok.get("content", {}) if isinstance(ok, dict) else {}
        if "application/json" not in content:
            raise NotRepresentable("no JSON success response")
        output = closed_schema(document, content["application/json"].get("schema"))
        if output["type"] != "object":
            raise NotRepresentable("a success response that is not an object")
        operation.output_schema = output
        operation.importable = True
    except NotRepresentable as why:
        operation.reason = str(why)
    return operation


def import_spec(document: dict[str, Any]) -> ImportResult:
    info = document.get("info") or {}
    result = ImportResult(title=str(info.get("title", "untitled"))[:80],
                          version=str(info.get("version", "0"))[:40])  # fmt: skip
    seen: set[str] = set()
    for path, item in (document.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method in METHODS:
            if method in item:
                if len(result.operations) >= MAX_OPERATIONS:
                    raise SpecRefused(f"more than {MAX_OPERATIONS} operations")
                operation = _operation(document, str(path), method, item[method])
                if operation.name in seen:
                    operation.name = f"{operation.name}_{len(result.operations)}"[:63]
                seen.add(operation.name)
                result.operations.append(operation)
    return result


def _toml_string(value: str) -> str:
    return json.dumps(value)  # a JSON string is a valid TOML basic string


def operations_toml(result: ImportResult, base_url: str) -> str:
    """The reviewer's file. Schemas are JSON in strings so the TOML stays flat and exact."""
    lines = [
        "# DRAFT generated by tools/import_openapi.py from a local OpenAPI document.",
        "# Every operation is disabled. Enable one only after reviewing its method, path,",
        "# schemas and side effect, registering its tool and permit, and passing make certify.",
        f"source_title = {_toml_string(result.title)}",
        f"source_version = {_toml_string(result.version)}",
        f"base_url = {_toml_string(loopback_url(base_url))}",
        "",
    ]
    for op in result.operations:
        lines += [
            "[[operations]]",
            f"name = {_toml_string(op.name)}",
            f"method = {_toml_string(op.method)}",
            f"path = {_toml_string(op.path)}",
            f"summary = {_toml_string(op.summary)}",
            f"side_effect = {_toml_string(op.side_effect)}",
            f"destructive = {'true' if op.destructive else 'false'}",
            f"importable = {'true' if op.importable else 'false'}",
            "enabled = false",
        ]
        if op.importable:
            lines.append(
                f"input_schema = {_toml_string(json.dumps(op.input_schema, sort_keys=True))}"
            )
            lines.append(
                f"output_schema = {_toml_string(json.dumps(op.output_schema, sort_keys=True))}"
            )
        else:
            lines.append(f"reason = {_toml_string(op.reason)}")
        lines.append("")
    return "\n".join(lines)
