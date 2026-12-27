"""Caller-supplied JSON Schemas for structured output (ADR-0047): a small, bounded subset.

``generate_structured_output`` lets a person say what shape an answer must have. The schema is
input like any other, so it is read into a normalised copy and anything outside the subset is
refused, never ignored: no references, no patterns (regular expressions can be made to run for
ever), no combinators, bounded depth, size and enumerations, every object closed. The normalised
copy is what the model is asked to follow and what its answer is checked against; the model's
own promise to follow it counts for nothing.
"""

from __future__ import annotations

import json
from typing import Any, NoReturn

from jsonschema import Draft202012Validator

MAX_SCHEMA_CHARS = 8000
MAX_OUTPUT_CHARS = 16_000
MAX_DEPTH = 6
MAX_PROPERTIES = 100
MAX_ENUM = 50
MAX_PROBLEMS = 10
_SCALARS = frozenset({"string", "integer", "number", "boolean", "null"})
_ANY = frozenset({"type", "description", "enum", "const"})
_KEYWORDS = {
    "object": _ANY | {"properties", "required", "additionalProperties"},
    "array": _ANY | {"items", "minItems", "maxItems"},
    "string": _ANY | {"minLength", "maxLength"},
    "integer": _ANY | {"minimum", "maximum"},
    "number": _ANY | {"minimum", "maximum"},
    "boolean": _ANY,
    "null": _ANY,
}
_MAX_GUIDED_LENGTH = 800
_MAX_GUIDED_ITEMS = 50
"""Longer bounds make a model server's grammar very large; they are checked, not guided."""


class SchemaRefused(ValueError):
    """The schema is outside the supported subset."""


def _refuse(why: str) -> NoReturn:
    raise SchemaRefused(why)


def _constant(name: str) -> NoReturn:
    raise ValueError(name)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    made = dict(pairs)
    if len(made) != len(pairs):
        raise ValueError("duplicate key")
    return made


def strict_json(text: str) -> Any:
    """JSON without duplicate keys, NaN or infinities. ValueError for anything else."""
    try:
        return json.loads(text, parse_constant=_constant, object_pairs_hook=_unique)
    except RecursionError:
        raise ValueError("too deep") from None


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, bool | int | float) or (
        isinstance(value, str) and len(value) <= 200)  # fmt: skip


class _Reader:
    def __init__(self) -> None:
        self.properties = 0

    def read(self, node: Any, depth: int) -> dict[str, Any]:
        if depth > MAX_DEPTH:
            _refuse("too deep")
        if not isinstance(node, dict):
            _refuse("not an object")
        given = node.get("type")
        types = [given] if isinstance(given, str) else given
        if not isinstance(types, list) or not types or not all(isinstance(t, str) for t in types):
            _refuse("no type")
        main = [t for t in types if t != "null"]
        if len(main) > 1 or len(set(types)) != len(types):
            _refuse("one type, or one type and null")
        kind = main[0] if main else "null"
        if kind not in _KEYWORDS or set(node) - _KEYWORDS[kind]:
            _refuse("unsupported type or keyword")
        made: dict[str, Any] = {"type": given}
        if "description" in node:
            if not isinstance(node["description"], str) or len(node["description"]) > 300:
                _refuse("description")
            made["description"] = node["description"]
        if "enum" in node:
            values = node["enum"]
            if not isinstance(values, list) or not 1 <= len(values) <= MAX_ENUM:
                _refuse("enum")
            made["enum"] = values
        if "const" in node:
            made["const"] = node["const"]
        if not all(map(_scalar, [*made.get("enum", []), *([made["const"]] if "const" in made
                                                          else [])])):  # fmt: skip
            _refuse("enum or const value")
        if kind == "object":
            self._object(node, made, depth)
        elif kind == "array":
            if "items" not in node:
                _refuse("an array says what it holds")
            made["items"] = self.read(node["items"], depth + 1)
            self._bounds(node, made, "minItems", "maxItems", whole=True)
        elif kind == "string":
            self._bounds(node, made, "minLength", "maxLength", whole=True)
        elif kind in ("integer", "number"):
            self._bounds(node, made, "minimum", "maximum", whole=False)
        return made

    def _object(self, node: dict[str, Any], made: dict[str, Any], depth: int) -> None:
        properties = node.get("properties")
        if not isinstance(properties, dict) or not properties:
            _refuse("an object names its properties")
        self.properties += len(properties)
        if self.properties > MAX_PROPERTIES:
            _refuse("too many properties")
        if node.get("additionalProperties", False) is not False:
            _refuse("objects are closed")
        for name in properties:
            if not 1 <= len(name) <= 64 or not name.isprintable():
                _refuse("property name")
        required = node.get("required", [])
        if (
            not isinstance(required, list)
            or not all(isinstance(r, str) and r in properties for r in required)
            or len(set(required)) != len(required)
        ):
            _refuse("required")
        made["properties"] = {n: self.read(p, depth + 1) for n, p in properties.items()}
        made["required"] = required
        made["additionalProperties"] = False

    @staticmethod
    def _bounds(node: dict[str, Any], made: dict[str, Any], low: str, high: str, *,
                whole: bool) -> None:  # fmt: skip
        for name in (low, high):
            if name in node:
                value = node[name]
                number = isinstance(value, int) or (not whole and isinstance(value, float))
                if not number or isinstance(value, bool) or (whole and not 0 <= value <= 100_000):
                    _refuse(name)
                made[name] = value
        if low in made and high in made and made[low] > made[high]:
            _refuse(f"{low} above {high}")


def read_schema(text: str) -> dict[str, Any]:
    """The normalised schema, or SchemaRefused."""
    if len(text) > MAX_SCHEMA_CHARS:
        _refuse("too long")
    try:
        given = strict_json(text)
    except ValueError:
        _refuse("not JSON")
    if not isinstance(given, dict) or given.get("type") != "object":
        _refuse("the root is an object")
    schema = _Reader().read(given, 1)
    Draft202012Validator.check_schema(schema)
    return schema


def guided(schema: dict[str, Any]) -> dict[str, Any]:
    """The schema as sent to the model server: large bounds are left to the check afterwards."""
    limits = {"minLength": _MAX_GUIDED_LENGTH, "maxLength": _MAX_GUIDED_LENGTH,
              "minItems": _MAX_GUIDED_ITEMS, "maxItems": _MAX_GUIDED_ITEMS}  # fmt: skip
    made = {k: v for k, v in schema.items() if k not in limits or v <= limits[k]}
    if "properties" in made:
        made["properties"] = {n: guided(p) for n, p in made["properties"].items()}
    if "items" in made:
        made["items"] = guided(made["items"])
    return made


def check_output(text: str, schema: dict[str, Any]) -> tuple[str | None, list[str]]:
    """The answer as compact JSON if it follows the schema; otherwise None and where it does not:
    a path into the caller's own schema and the rule, never a value the model wrote."""
    if len(text) > MAX_OUTPUT_CHARS:
        return None, ["too_large"]
    try:
        value = strict_json(text)
    except ValueError:
        return None, ["not_json"]
    problems = []
    for error in Draft202012Validator(schema).iter_errors(value):
        path = "".join(f"/{'*' if isinstance(p, int) else p}" for p in error.absolute_path)
        problems.append(f"{path or '/'} {error.validator}"[:200])
    if problems:
        return None, sorted(set(problems))[:MAX_PROBLEMS]
    compact = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if "\x00" in compact or "\\u0000" in compact:
        return None, ["not_text"]
    return compact, []
