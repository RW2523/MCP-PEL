"""ADR-0047, ``generate_structured_output``: a caller's JSON Schema is read into a bounded subset,
and the model's answer is judged by code, never by the model's word."""

from __future__ import annotations

import json
from typing import Any

import pytest

from pel_core.structured import (
    MAX_PROPERTIES,
    SchemaRefused,
    check_output,
    guided,
    read_schema,
)

INVOICE: dict[str, Any] = {
    "type": "object", "required": ["supplier", "total", "lines"],
    "properties": {
        "supplier": {"type": "string", "maxLength": 80, "description": "Who sent it"},
        "total": {"type": "number", "minimum": 0},
        "currency": {"type": ["string", "null"], "enum": ["EUR", "USD", None]},
        "paid": {"type": "boolean"},
        "lines": {"type": "array", "maxItems": 20, "items": {
            "type": "object", "required": ["what"],
            "properties": {"what": {"type": "string"}, "count": {"type": "integer"}}}},
    },
}  # fmt: skip


def text(schema: Any) -> str:
    return json.dumps(schema)


def test_a_supported_schema_is_closed_at_every_level() -> None:
    schema = read_schema(text(INVOICE))
    assert schema["additionalProperties"] is False
    line = schema["properties"]["lines"]["items"]
    assert line["additionalProperties"] is False
    assert line["required"] == ["what"]
    assert read_schema(text(schema)) == schema  # reading it again changes nothing


def deep(levels: int) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "string"}
    for _ in range(levels):
        node = {"type": "object", "properties": {"a": node}}
    return node


PROPS = {"a": {"type": "string"}}


@pytest.mark.parametrize("schema", [
    [], "x", {"type": "array", "items": {"type": "string"}}, {"type": "object"},
    {"type": "object", "properties": {}},
    {"type": "object", "properties": PROPS, "additionalProperties": True},
    {"type": "object", "properties": PROPS, "required": ["b"]},
    {"type": "object", "properties": PROPS, "required": ["a", "a"]},
    {"type": "object", "properties": {"a": {"$ref": "#"}}},
    {"type": "object", "properties": {"a": {"$ref": "https://example.invalid/x"}}},
    {"type": "object", "properties": {"a": {"type": "string", "pattern": "(a+)+$"}}},
    {"type": "object", "properties": {"a": {"type": "string", "format": "uri"}}},
    {"type": "object", "properties": PROPS, "patternProperties": {".*": {}}},
    {"type": "object", "properties": PROPS, "allOf": [{}]},
    {"type": "object", "properties": {"a": {"anyOf": [{"type": "string"}]}}},
    {"type": "object", "properties": {"a": {"type": ["string", "integer"]}}},
    {"type": "object", "properties": {"a": {"type": "array"}}},
    {"type": "object", "properties": {"a": {"type": "string", "enum": []}}},
    {"type": "object", "properties": {"a": {"type": "string", "enum": [{"x": 1}]}}},
    {"type": "object", "properties": {"a": {"type": "string", "maxLength": -1}}},
    {"type": "object", "properties": {"a": {"type": "string", "maxLength": True}}},
    {"type": "object", "properties": {"a": {"type": "integer", "minimum": 5, "maximum": 1}}},
    {"type": "object", "properties": {"a\u0000": {"type": "string"}}},
    {"type": "object", "properties": {f"p{i}": {"type": "string"}
                                      for i in range(MAX_PROPERTIES + 1)}},
    deep(6),
])  # fmt: skip
def test_anything_outside_the_subset_is_refused_not_ignored(schema: Any) -> None:
    with pytest.raises(SchemaRefused):
        read_schema(text(schema))


def test_depth_and_text_limits() -> None:
    assert read_schema(text(deep(5)))
    for bad in ("{", '{"type":"object","type":"object","properties":{"a":{"type":"null"}}}',
                '{"type":"object","properties":{"a":{"type":"number","minimum":NaN}}}',
                "[" * 7999, " " * 8001):  # fmt: skip
        with pytest.raises(SchemaRefused):
            read_schema(bad)


GOOD = {"supplier": "Synthetic Ltd", "total": 12.5, "currency": None, "lines": [{"what": "lamp"}]}


def test_an_answer_that_follows_the_schema_comes_back_compact() -> None:
    schema = read_schema(text(INVOICE))
    output, problems = check_output(json.dumps(GOOD, indent=4), schema)
    assert problems == []
    assert output is not None
    assert json.loads(output) == GOOD
    assert "\n" not in output


@pytest.mark.parametrize(("answer", "problem"), [
    ("Sure! Here is the JSON: {}", "not_json"),
    (json.dumps(GOOD)[:-5], "not_json"),  # cut off by the token limit
    ('{"supplier":"a","supplier":"b","total":1,"lines":[]}', "not_json"),
    ('{"supplier":"a","total":NaN,"lines":[]}', "not_json"),
    ('{"supplier":"a","total":1}', "/ required"),
    (json.dumps({**GOOD, "note": "secret words"}), "/ additionalProperties"),
    (json.dumps({**GOOD, "total": "12"}), "/total type"),
    (json.dumps({**GOOD, "currency": "GBP"}), "/currency enum"),
    (json.dumps({**GOOD, "lines": [{"what": 3}, {"what": 4}]}), "/lines/*/what type"),
    (json.dumps({**GOOD, "supplier": "a\u0000"}), "not_text"),
    ("x" * 16_001, "too_large"),
])  # fmt: skip
def test_an_answer_that_does_not_is_withheld_and_named_by_place(answer: str, problem: str) -> None:
    output, problems = check_output(answer, read_schema(text(INVOICE)))
    assert output is None
    assert problems == [problem]
    assert "secret words" not in str(problems)  # places and rules, never the model's text


def test_large_bounds_are_checked_but_not_sent_to_the_model_server() -> None:
    long = {"type": "string", "maxLength": 5000, "minLength": 1}
    many = {"type": "array", "maxItems": 500, "items": {"type": "string", "maxLength": 10}}
    schema = read_schema(text({"type": "object", "properties": {"a": long, "b": many}}))
    sent = guided(schema)["properties"]
    assert sent["a"] == {"type": "string", "minLength": 1}
    assert sent["b"] == {"type": "array", "items": {"type": "string", "maxLength": 10}}
    assert check_output(json.dumps({"a": "x" * 5001}), schema)[1] == ["/a maxLength"]
