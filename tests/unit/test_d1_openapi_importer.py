"""D1 OpenAPI importer (owner decision 2026-12-26): drafts only, local applications only.

Before it, describing an application's API to MCP-PEL meant writing every schema by hand. Now a
local application's OpenAPI document becomes a draft whose operations are all disabled, typed
with closed schemas, and refused where they cannot be typed closely; nothing is fetched, enabled
or registered.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

from pel_core.sdk import certify_manifest, load_manifest
from pel_core.sdk.openapi import SpecRefused, closed_schema, import_spec, load_spec

ROOT = Path(__file__).resolve().parents[2]


def _tool() -> Any:
    sys.path.insert(0, str(ROOT / "tools"))
    spec = importlib.util.spec_from_file_location(
        "import_openapi", ROOT / "tools/import_openapi.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SPEC: dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Synthetic local app", "version": "1.2.3"},
    "servers": [{"url": "https://api.example.invalid"}],  # ignored: the base URL is the operator's
    "paths": {
        "/v1/summaries": {
            "post": {
                "operationId": "createSummary",
                "summary": "Summarise a synthetic text.",
                "requestBody": {"content": {"application/json": {
                    "schema": {"$ref": "#/components/schemas/SummaryRequest"}}}},
                "responses": {"200": {"content": {"application/json": {
                    "schema": {"$ref": "#/components/schemas/Summary"}}}}},
            },
        },
        "/v1/items/{item_id}": {
            "get": {
                "operationId": "getItem",
                "parameters": [{"name": "item_id", "in": "path", "schema": {"type": "string"}},
                               {"name": "verbose", "in": "query", "schema": {"type": "boolean"}}],
                "responses": {"200": {"content": {"application/json": {"schema": {
                    "type": "object", "properties": {"name": {"type": "string"}}}}}}},
            },
            "delete": {
                "operationId": "deleteItem",
                "parameters": [{"name": "item_id", "in": "path", "schema": {"type": "string"}}],
                "responses": {"200": {"content": {"application/json": {"schema": {
                    "type": "object", "properties": {"deleted": {"type": "boolean"}}}}}}},
            },
        },
        "/v1/anything": {
            "post": {
                "operationId": "freeForm",
                "requestBody": {"content": {"application/json": {"schema": {
                    "type": "object", "additionalProperties": True}}}},
                "responses": {"200": {"content": {"application/json": {"schema": {
                    "type": "object", "properties": {"ok": {"type": "boolean"}}}}}}},
            },
        },
        "/v1/upload": {
            "post": {
                "operationId": "upload",
                "requestBody": {"content": {"application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}}}},
                "responses": {"200": {"content": {"application/json": {"schema": {
                    "type": "object", "properties": {"ok": {"type": "boolean"}}}}}}},
            },
        },
    },
    "components": {"schemas": {
        "SummaryRequest": {"type": "object", "required": ["text"], "properties": {
            "text": {"type": "string", "maxLength": 50_000},
            "style": {"type": "string", "enum": ["short", "long"]}}},
        "Summary": {"type": "object", "properties": {"summary": {"type": "string"}}},
    }},
}  # fmt: skip


def _write(tmp_path: Path, document: dict[str, Any], suffix: str = ".json") -> Path:
    path = tmp_path / f"spec{suffix}"
    if suffix == ".json":
        path.write_text(json.dumps(document))
    else:
        yaml = pytest.importorskip("yaml")
        path.write_text(yaml.safe_dump(document))
    return path


def _draft(tmp_path: Path) -> Path:
    path: Path = _tool().import_to_draft(
        _write(tmp_path, SPEC), "synth-app", "http://127.0.0.1:18090", drafts=tmp_path / "drafts"
    )
    return path


def test_operations_are_typed_closed_and_all_disabled(tmp_path: Path) -> None:
    target = _draft(tmp_path)
    with (target / "operations.toml").open("rb") as handle:
        operations = {op["name"]: op for op in tomllib.load(handle)["operations"]}
    assert set(operations) == {"createsummary", "getitem", "deleteitem", "freeform", "upload"}
    assert all(op["enabled"] is False for op in operations.values())
    summary = operations["createsummary"]
    assert summary["importable"] is True
    assert summary["side_effect"] == "private_write"
    schema = json.loads(summary["input_schema"])
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["text"]
    assert schema["properties"]["text"]["maxLength"] == 20_000  # bounded, whatever the spec said
    get = operations["getitem"]
    assert get["side_effect"] == "none"
    assert json.loads(get["input_schema"])["required"] == ["item_id"]
    assert operations["deleteitem"]["destructive"] is True
    assert operations["freeform"] == {**operations["freeform"], "importable": False,
                                      "reason": "a free-form object"}  # fmt: skip
    assert operations["upload"]["importable"] is False
    assert "input_schema" not in operations["upload"]


def test_the_draft_is_proposed_inert_and_names_its_gaps(tmp_path: Path) -> None:
    target = _draft(tmp_path)
    manifest = load_manifest(target / "synth-app.toml")
    assert manifest.support.value == "proposed"
    with (target / "operations.toml").open("rb") as handle:
        assert tomllib.load(handle)["base_url"] == "http://127.0.0.1:18090"
    checks = {f.check for f in certify_manifest(target / "synth-app.toml", ROOT).findings}
    assert {"tool", "license", "source", "image_digest", "step_limits"} <= checks


def test_yaml_is_read_safely(tmp_path: Path) -> None:
    result = import_spec(load_spec(_write(tmp_path, SPEC, ".yaml")))
    assert len(result.operations) == 5
    unsafe = tmp_path / "unsafe.yaml"
    unsafe.write_text("openapi: 3.0.0\nx: !!python/object/apply:os.system ['id']\n")
    with pytest.raises(Exception, match=r"constructor|tag"):
        load_spec(unsafe)


@pytest.mark.parametrize(
    "url", ["http://localhost:18090", "https://127.0.0.1:18090", "http://10.0.0.8:18090",
            "http://api.example.com", "http://127.0.0.1:80"],
)  # fmt: skip
def test_only_loopback_applications(tmp_path: Path, url: str) -> None:
    with pytest.raises(ValueError, match="127"):
        _tool().import_to_draft(_write(tmp_path, SPEC), "synth-app", url,
                                drafts=tmp_path / "drafts")  # fmt: skip
    assert not (tmp_path / "drafts").exists()


def test_refused_documents(tmp_path: Path) -> None:
    remote = json.loads(json.dumps(SPEC))
    remote["paths"]["/v1/summaries"]["post"]["requestBody"]["content"]["application/json"][
        "schema"] = {"$ref": "https://evil.example/schema.json"}  # fmt: skip
    with pytest.raises(SpecRefused, match="outside the document"):
        import_spec(remote)
    big = tmp_path / "big.json"
    big.write_text(json.dumps({"openapi": "3.0.0", "pad": "x" * (2 * 1024 * 1024)}))
    with pytest.raises(SpecRefused, match="2 MiB"):
        load_spec(big)
    swagger = tmp_path / "swagger.json"
    swagger.write_text(json.dumps({"swagger": "2.0"}))
    with pytest.raises(SpecRefused, match="OpenAPI 3"):
        load_spec(swagger)
    text_file = tmp_path / "spec.txt"
    text_file.write_text("{}")
    with pytest.raises(SpecRefused, match="json"):
        load_spec(text_file)


def test_loose_schemas_are_not_representable() -> None:
    from pel_core.sdk.openapi import NotRepresentable

    for schema in ({"oneOf": [{"type": "string"}]}, {"type": "object"},
                   {"type": "object", "properties": {"a": {"type": "string"}},
                    "additionalProperties": True}, {"type": "null"}):  # fmt: skip
        with pytest.raises(NotRepresentable):
            closed_schema({}, schema)


def test_the_importer_has_no_network_code() -> None:
    for path in (ROOT / "src/pel_core/sdk/openapi.py", ROOT / "tools/import_openapi.py"):
        tree = ast.parse(path.read_text())
        modules = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)
                   for a in n.names}  # fmt: skip
        modules |= {(n.module or "").split(".")[0] for n in ast.walk(tree)
                    if isinstance(n, ast.ImportFrom)}  # fmt: skip
        assert not modules & {"httpx", "httpx2", "socket", "urllib", "requests", "ssl"}, path
