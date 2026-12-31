"""An imported operation says where each argument came from, and never mixes two of them up.

The importer made names safe and forgot the real ones: ``pageSize`` became ``pagesize`` with no
trace of its name or of where the application expects it, ``user-id`` and ``user_id`` became one
argument, and parameters given for a whole path, or a body given by reference, were left out.
"""

from __future__ import annotations

import json
import tomllib
from typing import Any

import pytest

from pel_core.private_api.config import Action, only_declared
from pel_core.sdk.openapi import Operation, import_spec, operations_toml

OK: dict[str, Any] = {"200": {"content": {"application/json": {"schema": {
    "type": "object", "properties": {"ok": {"type": "boolean"}}}}}}}  # fmt: skip
TEXT = {"type": "string", "maxLength": 40}


def imported(path: str, method: str, spec: dict[str, Any], shared: list[Any] | None = None,
             **components: Any) -> Operation:  # fmt: skip
    document = {
        "openapi": "3.0.3", "info": {"title": "Synthetic", "version": "1"},
        "paths": {path: {"parameters": shared or [], method: {"responses": OK, **spec}}},
        "components": components,
    }  # fmt: skip
    (operation,) = import_spec(document).operations
    return operation


def parameter(name: str, place: str, **more: Any) -> dict[str, Any]:
    return {"name": name, "in": place, "schema": TEXT, **more}


def body(schema: dict[str, Any]) -> dict[str, Any]:
    return {"content": {"application/json": {"schema": schema}}}


def test_the_draft_says_the_real_name_and_place_of_every_argument() -> None:
    operation = imported("/orders/{orderId}", "post", {
        "operationId": "changeOrder",
        "parameters": [parameter("orderId", "path"), parameter("pageSize", "query"),
                       parameter("filter[city]", "query", required=True)],
        "requestBody": body({"type": "object", "required": ["unitPrice"], "properties": {
            "unitPrice": {"type": "number"},
            "deliverTo": {"type": "object", "properties": {"postCode": TEXT, "post_code": TEXT}},
        }}),
    })  # fmt: skip
    assert operation.importable, operation.reason
    text = operations_toml(import_spec({}), "http://127.0.0.1:18090")
    assert tomllib.loads(text).get("operations") is None
    document = import_spec({})
    document.operations.append(operation)
    (draft,) = tomllib.loads(operations_toml(document, "http://127.0.0.1:18090"))["operations"]
    assert draft["enabled"] is False
    assert [(p["argument"], p["name"], p["in"]) for p in draft["parameters"]] == [
        ("orderid", "orderId", "path"),
        ("pageSize", "pageSize", "query"),
        ("filter_city", "filter[city]", "query"),
        ("unitPrice", "unitPrice", "body"),
        ("deliverTo", "deliverTo", "body"),
    ]
    schema = json.loads(draft["input_schema"])
    assert set(schema["properties"]) == {p["argument"] for p in draft["parameters"]}
    assert schema["required"] == ["filter_city", "orderid", "unitPrice"]
    # Inside the body nothing is renamed: it is sent as it stands.
    assert set(schema["properties"]["deliverTo"]["properties"]) == {"postCode", "post_code"}


@pytest.mark.parametrize(("path", "spec", "both"), [
    ("/a", {"parameters": [parameter("user-id", "query"), parameter("user_id", "query")]},
     ("user-id (query)", "user_id (query)")),
    ("/a/{id}", {"parameters": [parameter("id", "path"), parameter("id", "query")]},
     ("id (path)", "id (query)")),
    ("/a/{ID}", {"parameters": [parameter("ID", "path")],
                 "requestBody": body({"type": "object", "properties": {"id": TEXT}})},
     ("ID (path)", "id (body)")),
])  # fmt: skip
def test_two_that_would_share_a_name_are_refused_by_name(
    path: str, spec: dict[str, Any], both: tuple[str, str]
) -> None:
    operation = imported(path, "post", spec)
    assert not operation.importable
    assert operation.input_schema is None
    assert all(name in operation.reason for name in both), operation.reason


def test_an_answer_keeps_the_names_the_application_uses() -> None:
    """Only fields named in a reviewed output schema are shown (ADR-0052); a renamed one matched
    nothing, so the whole answer was left out."""
    answer = {"type": "object", "properties": {"orderId": TEXT, "order-id": TEXT}}
    operation = imported("/a", "get", {"responses": {"200": {"content": {"application/json": {
        "schema": answer}}}}})  # fmt: skip
    assert operation.output_schema is not None
    given = {"orderId": "A1", "order-id": "A2"}
    assert only_declared(operation.output_schema, given) == (given, False)


def test_a_draft_action_fits_a_private_application_file() -> None:
    operation = imported("/orders/{reference}", "get", {
        "parameters": [parameter("reference", "path"), parameter("sortBy", "query")]})  # fmt: skip
    action = Action.model_validate({
        "id": "get_order", "description": "One order by its reference.",
        "method": operation.method, "path": operation.path, "effect": "read",
        "input_schema": json.dumps(operation.input_schema),
        "output_schema": json.dumps(operation.output_schema),
    })  # fmt: skip
    path, _ = action.target({"reference": "A/1", "sortBy": "city"})
    assert path == "/orders/A%2F1?sortBy=city"  # the application's own spelling


def test_parameters_of_the_whole_path_belong_to_each_operation() -> None:
    shared = [parameter("id", "path"), parameter("lang", "query")]
    own = {"name": "lang", "in": "query", "schema": {"type": "string", "enum": ["de", "en"]}}
    operation = imported("/a/{id}", "get", {"parameters": [own]}, shared)
    assert operation.importable, operation.reason
    assert [(p.name, p.place) for p in operation.parameters] == [("id", "path"), ("lang", "query")]
    assert operation.input_schema is not None
    assert operation.input_schema["properties"]["lang"]["enum"] == ["de", "en"]


def test_nothing_is_left_out_in_silence() -> None:
    by_reference = imported("/a", "post", {"requestBody": {"$ref": "#/components/requestBodies/B"}},
                            requestBodies={"B": body({"type": "object", "properties":
                                                      {"note": TEXT}})})  # fmt: skip
    assert [(p.name, p.place) for p in by_reference.parameters] == [("note", "body")]
    undeclared = imported("/a/{id}", "get", {})
    assert not undeclared.importable
    assert "id" in undeclared.reason
    header = imported("/a", "get", {"parameters": [parameter("X-Trace", "header")]})
    assert (header.importable, "X-Trace" in header.reason) == (False, True)
    many = {"type": "object", "properties": {f"f{i}": TEXT for i in range(65)}}
    assert "64" in imported("/a", "post", {"requestBody": body(many)}).reason
    a_list = imported("/a", "post", {"requestBody": body({"type": "array", "items": TEXT})})
    assert not a_list.importable  # it ended the whole import before


def test_operations_keep_apart_and_any_text_can_be_written() -> None:
    long = "x" * 70
    document = {"openapi": "3.0.3", "paths": {
        f"/{n}": {"get": {"operationId": long, "summary": "Fine \U0001f600\x7f", "responses": OK}}
        for n in range(3)
    }}  # fmt: skip
    result = import_spec(document)
    names = {op.name for op in result.operations}
    assert len(names) == 3
    assert max(map(len, names)) <= 63
    drafts = tomllib.loads(operations_toml(result, "http://127.0.0.1:18090"))["operations"]
    assert drafts[0]["summary"] == "Fine \U0001f600\x7f"
