"""The OpenAPI 3.1 document of the application API (AP4, ADR-0045), built from the code.

Paths come from ``pel_core.api.routes`` (the table the server itself uses); the bodies and
answers of tool routes are the tools' own closed schemas; the conversation requests are the
handlers' own Pydantic models. The few answers the API composes itself are described here, and a
services test validates real answers against them. ``tools/api_reference.py`` writes the document.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pel_core.api.routes import CHAT_ROUTES, OWN_ROUTES, ROUTES
from pel_core.schemas import CapabilityDefinition
from pel_core.scopes import required_scope

Schema = dict[str, Any]
_PARAMETER = re.compile(r"\{([a-z_]+)(?::[a-z]+)?\}")
NAMES = {"cid": "conversation_id", "mid": "message_id", "pid": "project_id"}
"""Readable names for the short path parameters."""

TIME: Schema = {"type": "string", "format": "date-time"}
TEXT: Schema = {"type": "string"}
JOB_STATES = ["queued", "running", "retry_wait", "cancel_requested", "succeeded", "failed",
              "canceled", "timed_out"]  # fmt: skip


def _object(required: Mapping[str, Schema], optional: Mapping[str, Schema] | None = None) -> Schema:
    return {"type": "object", "additionalProperties": False, "required": list(required),
            "properties": {**required, **(optional or {})}}  # fmt: skip


def _list(items: Schema) -> Schema:
    return {"type": "array", "items": items}


def _ref(name: str) -> Schema:
    return {"$ref": f"#/components/schemas/{name}"}


_PROJECT = _object({"id": TEXT, "name": TEXT})
_MESSAGE_COMMON: dict[str, Schema] = {
    "id": TEXT, "conversation_id": TEXT, "seq": {"type": "integer"},
    "mode": {"enum": ["auto", "text", "assistant"], "description": "`assistant`: made in the "
             "workspace's chat; an application sends `auto` or `text`."}, "created_at": TIME,
}  # fmt: skip
OWN_SCHEMAS: dict[str, Schema] = {
    "Error": {
        **_object({"error": TEXT}, {"review_id": {**TEXT, "description": "The approval request "
                  "to wait for, with `approval_required`."}}),
        "description": "The one error shape: a code, never a detail about your input.",
    },
    "Capabilities": _object({
        "api_version": TEXT,
        "tools": _list(_object({
            "name": TEXT, "version": TEXT, "description": TEXT, "group": TEXT,
            "kind": {"enum": ["read", "write"]},
            "input_schema": {"type": "object"}, "output_schema": {"type": "object"},
        })),
    }),
    "ToolOutput": {"type": "object", "description": "The tool's `output_schema` from "
                   "`GET capabilities`."},
    "Events": _object({
        "items": _list(_object({
            "kind": {"enum": ["job", "approval", "access_request"]}, "id": TEXT, "state": TEXT,
            "at": TIME}, {"tool": {**TEXT, "description": "For a job: the tool's name."}})),
        "next": {**TEXT, "description": "Opaque. Send it back as `after`."},
    }),
    "Notifications": _object({
        "items": _list(_object({"kind": {"const": "job_finished"}, "job_id": TEXT, "text": TEXT,
                                "at": TIME})),
        "next": TEXT,
    }),
    "Devices": _object({
        "this_application": _object({"client_id": TEXT, "device_id": TEXT, "scopes": _list(TEXT)}),
        "workspace_sessions": _list(_object({
            "handle": TEXT, "label": TEXT, "address": {"enum": ["loopback", "tailnet"]},
            "current": {"type": "boolean"}, "started_seconds_ago": {"type": "integer"},
            "seen_seconds_ago": {"type": "integer"}})),
    }),
    "Project": _PROJECT,
    "ProjectList": _object({"projects": _list(_ref("Project"))}),
    "ConversationList": _object({
        "conversations": _list(_object({"id": TEXT, "title": TEXT,
                                        "project_id": {"type": ["string", "null"]},
                                        "updated_at": TIME})),
        "projects": _list(_ref("Project")),
        "modes": _list({"enum": ["auto", "text"]}),
        "memory_allowed": {"const": False, "description": "An application never uses the "
                           "person's saved notes."},
        "retention_days": {"type": "integer"},
    }),
    "ConversationMade": _object({"id": TEXT, "title": TEXT,
                                 "project_id": {"type": ["string", "null"]}}),
    "UserMessage": _object({**_MESSAGE_COMMON, "role": {"const": "user"},
                            "body": {"type": ["string", "null"]}}),
    "Answer": _object(
        {**_MESSAGE_COMMON, "role": {"const": "assistant"},
         "tool": {**TEXT, "description": "The tool that ran: `ask`, `generate_text` or, in "
                  "`assistant` mode, any tool."}, "reply_to": {"type": ["string", "null"]}},
        {"state": {"enum": [*JOB_STATES, "unavailable", "not_kept"], "description": "`unavailable`"
                   ": the result may no longer be released to you (`error_code` says why). "
                   "`not_kept`: an answer shown once in the workspace and not stored."},
         "attempts": {"type": "integer"},
         "waiting_for": {"enum": ["model_start"], "description": "Only while a running job "
                         "waits for its local model to start (minutes)."},
         "error_code": TEXT,
         "step": {"enum": ["choice", "run"], "description": "`assistant` mode only: the step "
                  "that suggested a tool, or a tool run."},
         "arguments": {"type": "object", "description": "A tool run's inputs."},
         "proposal": {"type": "object", "description": "The tool a `choice` step suggested."},
         "superseded": {"type": "boolean", "description": "The suggestion already ran."},
         "result": {"type": "object", "description": "The released result, once `succeeded`: "
                    "the tool's output."}}),
    "Conversation": _object({
        "id": TEXT, "title": TEXT, "project_id": {"type": ["string", "null"]},
        "messages": _list({"oneOf": [_ref("UserMessage"), _ref("Answer")]}),
        "earlier": {"type": "integer", "description": "How many older messages there are."},
    }),
    "Sent": _object({
        "message": _ref("UserMessage"), "answer": _ref("Answer"),
        "context": {"oneOf": [{"type": "null"}, _object({
            "turns_included": {"type": "integer"}, "turns_left_out": {"type": "integer"},
            "memory_items": {"type": "integer"}, "prompt_chars": {"type": "integer"}})]},
    }),
    "Changed": _object({"changed": {"const": True}}),
    "Deleted": _object({"deleted": {"const": True}}),
}  # fmt: skip

ERRORS: dict[str, str] = {
    "401": "`sign_in_required`: no token, an expired or foreign one, or access was revoked.",
    "403": "`policy_denied` (also: outside this application's scopes, not yours, or no such tool), "
    "`release_denied`, `approval_required` (with `review_id`), `not_permitted`.",
    "404": "`not_found`: no such conversation, message or project of yours.",
    "409": "`resource_queued` or `quota_exceeded` (a limit is reached: try later), `canceled`, "
    "`timeout`, `too_many`, `conversation_full`, `still_running`.",
    "410": "`result_expired`: the result is no longer kept.",
    "413": "`too_large`: refused before it was read.",
    "422": "`invalid_schema` or `invalid`: the request does not fit; "
    "`idempotency_not_supported`: this route takes no `Idempotency-Key`.",
    "429": "`rate_limited`: wait and try again.",
    "503": "`not_installed`, `backend_unhealthy`, `internal_error` or `unavailable`.",
}
_ALWAYS = ("401", "403", "422", "429", "503")


def _path(route: str) -> tuple[str, list[Schema]]:
    names = [NAMES.get(n, n) for n in _PARAMETER.findall(route)]
    path = _PARAMETER.sub(lambda m: "{" + NAMES.get(m[1], m[1]) + "}", route)
    return f"/{path}", [
        {"name": n, "in": "path", "required": True, "schema": TEXT} for n in names
    ]  # fmt: skip


def _query(name: str, schema: Schema | None = None) -> Schema:
    return {"name": name, "in": "query", "required": False, "schema": schema or TEXT}


IDEMPOTENCY: Schema = {
    "name": "Idempotency-Key", "in": "header", "required": False,
    "schema": {"type": "string", "pattern": "^[A-Za-z0-9_-]{8,64}$"},
    "description": "Repeat a request safely: the same key returns the first job or message.",
}  # fmt: skip


def _responses(answers: Schema, status: int, extra: tuple[str, ...]) -> Schema:
    error = {"application/json": {"schema": _ref("Error")}}
    found: Schema = {
        str(status): {"description": "OK" if status == 200 else "Created",
                      "content": {"application/json": {"schema": answers}}}
    }  # fmt: skip
    for code in sorted({*_ALWAYS, *extra}):
        found[code] = {"description": ERRORS[code], "content": error}
    return found


def _operation(name: str, tag: str, summary: str, parameters: list[Schema], scope: str,
               responses: Schema, body: Schema | None) -> Schema:  # fmt: skip
    made: Schema = {"operationId": name, "tags": [tag], "summary": summary,
                    "x-pel-scope": scope, "parameters": parameters}  # fmt: skip
    if body is not None:
        made["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
    made["responses"] = responses
    return made


def _takes_key(definition: CapabilityDefinition) -> bool:
    properties = definition.input_schema.get("properties")
    return isinstance(properties, dict) and "idempotency_key" in properties


def build(tools: Mapping[str, CapabilityDefinition], groups: Mapping[str, str]) -> Schema:
    """The document. ``tools`` are the catalog's definitions, ``groups`` their scope groups."""
    paths: dict[str, Schema] = {}
    schemas: dict[str, Schema] = dict(OWN_SCHEMAS)

    for own in OWN_ROUTES:
        path, parameters = _path(own.path)
        parameters += [_query(q) for q in own.query_args]
        body = None
        extra: tuple[str, ...] = ()
        if own.handler == "any_tool":
            parameters.append(IDEMPOTENCY)
            body = {"type": "object", "description": "The tool's `input_schema`."}
            extra = ("409", "410", "413")
        tag = "Discovery" if own.handler in ("capabilities", "any_tool") else "Following"
        paths.setdefault(path, {})[own.method.lower()] = _operation(
            own.handler, tag, own.summary, parameters, own.needs,
            _responses(_ref(own.answers), 200, extra), body,
        )  # fmt: skip

    for route in ROUTES:
        path, parameters = _path(route.path)
        definitions = [tools[name] for name in route.reachable]
        for d in definitions:
            schemas[f"{d.name}_output"] = dict(d.output_schema)
        first = definitions[0]
        properties = first.input_schema.get("properties")
        declared: dict[str, Any] = dict(properties) if isinstance(properties, dict) else {}
        parameters += [_query(q, declared.get(q)) for q in route.query_args]
        if all(_takes_key(d) for d in definitions):
            parameters.append(IDEMPOTENCY)
        body = None
        if route.body:
            for d in definitions:
                schemas[f"{d.name}_input"] = dict(d.input_schema)
            refs = [_ref(f"{d.name}_input") for d in definitions]
            choice: Schema = {"oneOf": refs}
            body = refs[0] if len(refs) == 1 else choice
        outputs = [_ref(f"{d.name}_output") for d in definitions]
        either: Schema = {"anyOf": outputs}
        paths.setdefault(path, {})[route.method.lower()] = _operation(
            first.name, route.tag, " ".join(d.description for d in definitions), parameters,
            required_scope(first, groups[first.name]),
            _responses(outputs[0] if len(outputs) == 1 else either, 200,
                       ("409", "410", "413") if route.body else ("409", "410")),
            body,
        )  # fmt: skip

    for chat in CHAT_ROUTES:
        path, parameters = _path(chat.path)
        parameters += [_query(q) for q in chat.query_args]
        if chat.idempotent_key:
            parameters.append(IDEMPOTENCY)
        body = None
        if chat.request is not None:
            schemas[chat.request.__name__] = _model(chat.request.model_json_schema())
            body = _ref(chat.request.__name__)
        paths.setdefault(path, {})[chat.method.lower()] = _operation(
            chat.handler, "Conversations", chat.summary, parameters, chat.scope,
            _responses(_ref(chat.answers), chat.status,
                       ("404", "409", "413") if body else ("404", "409")),
            body,
        )  # fmt: skip

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "MCP-PEL application API", "version": "1",
            "description": "Generated by tools/api_reference.py from the code; do not edit. "
            "Private to one DGX Spark: off by default (PEL_ENABLE_APP_API) and served on its "
            "loopback address only. See docs/APPLICATION_API.md.",
        },
        "servers": [{"url": "http://127.0.0.1:8765/api/v1"}],
        "security": [{"pelApi": []}],
        "components": {
            "securitySchemes": {"pelApi": {
                "type": "http", "scheme": "bearer", "bearerFormat": "JWT",
                "description": "A person's access token issued to an owner-registered application "
                "(OAuth 2.1 authorization code with PKCE S256, scope `pel-api`, 5 minutes).",
            }},
            "schemas": {name: schemas[name] for name in sorted(schemas)},
        },
        "paths": {path: paths[path] for path in sorted(paths)},
    }  # fmt: skip


def _model(schema: Schema) -> Schema:
    """A flat Pydantic model's schema (these request models nest nothing)."""
    if "$defs" in schema:
        raise ValueError("a nested request model needs its definitions moved to components")
    return schema
