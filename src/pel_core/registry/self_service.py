"""Self-service capabilities (F1, ADR-0033): what the caller may do, may receive and may use.

Each one answers only about the caller (their identity, grant, receipts and the tools they may
already use) and returns closed, bounded shapes: rounded or bucketed machine facts, never another
person, a prompt, a path or a secret.
"""

from __future__ import annotations

from typing import Any

from pel_core.models import MODEL_IDS
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

ID: dict[str, Any] = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"}
NULLABLE_ID: dict[str, Any] = {
    "type": ["string", "null"], "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$",
}  # fmt: skip
TOOL: dict[str, Any] = {"type": "string", "pattern": "^[a-z][a-z0-9_]{2,63}$"}
CODE: dict[str, Any] = {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,40}$"}
TIME: dict[str, Any] = {"type": ["string", "null"], "format": "date-time", "maxLength": 40}
RECEIPT_ID: dict[str, Any] = {"type": "string", "pattern": "^rcpt-[0-9a-f]{32}$"}
NO_ARGUMENTS = _closed({}, [])
APPLICATION_STATES = ["none", "ready", "cold", "unavailable", "unknown"]

GET_MY_PERMISSIONS = CapabilityDefinition(
    name="get_my_permissions",
    version="0.1.0",
    description=(
        "Who the server resolved you to (roles, tenant, device, purpose, grant expiry, agent "
        "delegation) and the tools you may use now. Your own permissions only."
    ),
    input_schema=NO_ARGUMENTS,
    output_schema=_closed(
        {
            "user_id": ID,
            "tenant_id": ID,
            "roles": {"type": "array", "items": ID, "maxItems": 16},
            "device_enrolled": {"type": "boolean"},
            "recipient_profile": {"type": "string", "enum": ["external_safe", "managed_viewer"]},
            "purpose": NULLABLE_ID,
            "grant_id": NULLABLE_ID,
            "grant_expires_at": TIME,
            "session_expires_at": {"type": "string", "format": "date-time", "maxLength": 40},
            "agent_id": NULLABLE_ID,
            "acting_for": NULLABLE_ID,
            "tools": {
                "type": "array",
                "maxItems": 96,
                "items": _closed(
                    {"name": TOOL, "kind": {"type": "string", "enum": ["read-only", "write"]}},
                    ["name", "kind"],
                ),
            },
        },
        [
            "user_id",
            "tenant_id",
            "roles",
            "device_enrolled",
            "recipient_profile",
            "purpose",
            "grant_id",
            "grant_expires_at",
            "session_expires_at",
            "agent_id",
            "acting_for",
            "tools",
        ],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

GET_DISCLOSURE_STATUS = CapabilityDefinition(
    name="get_disclosure_status",
    version="0.1.0",
    description=(
        "The disclosure limits that apply to you: for each private release you may receive, the "
        "smallest group, how many releases your grant allows and has used, and the yes/no limit."
    ),
    input_schema=NO_ARGUMENTS,
    output_schema=_closed(
        {
            "grant_id": NULLABLE_ID,
            "releases": {
                "type": "array",
                "maxItems": 16,
                "items": _closed(
                    {
                        "tool": {
                            "type": "string",
                            "enum": ["compute_privately", "compare_privately"],
                        },
                        "resource": ID,
                        "format": {"type": "string", "enum": ["aggregate", "boolean"]},
                        "policy_id": ID,
                        "minimum_group_size": {"type": "integer", "minimum": 1},
                        "releases_per_grant": {"type": "integer", "minimum": 0},
                        "used_by_this_grant": {"type": "integer", "minimum": 0},
                        "remaining": {"type": "integer", "minimum": 0},
                        "yes_no_per_cohort": {"type": ["integer", "null"], "minimum": 0},
                    },
                    [
                        "tool",
                        "resource",
                        "format",
                        "policy_id",
                        "minimum_group_size",
                        "releases_per_grant",
                        "used_by_this_grant",
                        "remaining",
                        "yes_no_per_cohort",
                    ],
                ),
            },
        },
        ["grant_id", "releases"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

RECEIPT_PROBLEMS = [
    "not_found", "not_canonical", "unknown_format", "mismatched_ids", "unknown_signing_key",
    "bad_signature", "response_unreadable", "response_names_other_receipt", "response_mismatch",
]  # fmt: skip

VERIFY_RECEIPT = CapabilityDefinition(
    name="verify_receipt",
    version="0.1.0",
    description=(
        "Check a signed receipt issued to you: its form, signing key and signature, and, if you "
        "pass the response you received, that the response is the one it signed."
    ),
    input_schema=_closed(
        {
            "receipt_id": RECEIPT_ID,
            "response_json": {"type": "string", "minLength": 2, "maxLength": 16384},
        },
        ["receipt_id"],
    ),
    output_schema=_closed(
        {
            "receipt_id": RECEIPT_ID,
            "valid": {"type": "boolean"},
            "problem": {"type": ["string", "null"], "enum": [*RECEIPT_PROBLEMS, None]},
            "issued_at": TIME,
            "capability": {"type": ["string", "null"], "pattern": "^[a-z][a-z0-9_]{2,63}$"},
            "policy_id": NULLABLE_ID,
            "release_format": {"type": ["string", "null"], "pattern": "^[a-z_]{1,32}$"},
            "response_checked": {"type": "boolean"},
        },
        [
            "receipt_id",
            "valid",
            "problem",
            "issued_at",
            "capability",
            "policy_id",
            "release_format",
            "response_checked",
        ],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

_MODEL = _closed(
    {
        "id": {"type": "string", "enum": list(MODEL_IDS)},
        "application": ID,
        "kind": {"type": "string", "enum": ["text_and_vision", "embedding", "planner",
                                             "planner_fallback", "image"]},
        "licence": {"type": "string", "maxLength": 80},
        "support": {"type": "string", "enum": ["proposed", "mock-tested", "device-verified",
                                                "unsupported", "deferred"]},
        "tools": {"type": "array", "items": TOOL, "maxItems": 16},
    },
    ["id", "application", "kind", "licence", "support", "tools"],
)  # fmt: skip

LIST_MODELS = CapabilityDefinition(
    name="list_models",
    version="0.1.0",
    description=(
        "The local models behind the tools you may use: model, application, kind, licence and "
        "support label. Everything runs on this Spark; nothing is sent to a cloud model."
    ),
    input_schema=NO_ARGUMENTS,
    output_schema=_closed(
        {"models": {"type": "array", "items": _MODEL, "maxItems": 16}}, ["models"]
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

GET_MODEL_STATUS = CapabilityDefinition(
    name="get_model_status",
    version="0.1.0",
    description=(
        "Whether one local model you may use is ready, would need a cold start, or cannot run "
        "now, with a reason code. A forecast only: starting a job still decides."
    ),
    input_schema=_closed({"model": {"type": "string", "enum": list(MODEL_IDS)}}, ["model"]),
    output_schema=_closed(
        {
            "model": {"type": "string", "enum": list(MODEL_IDS)},
            "application": NULLABLE_ID,
            "state": {"type": "string", "enum": ["ready", "cold", "unavailable"]},
            "reason": CODE,
        },
        ["model", "application", "state", "reason"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

GET_SYSTEM_STATUS = CapabilityDefinition(
    name="get_system_status",
    version="0.1.0",
    description=(
        "The state of this server as far as your tools go: overall state, whether an emergency "
        "stop is in force, each of your tools' model readiness and pool load, and GPU heat."
    ),
    input_schema=NO_ARGUMENTS,
    output_schema=_closed(
        {
            "state": {"type": "string", "enum": ["ok", "degraded", "stopped"]},
            "emergency_stop": {"type": "boolean"},
            "gpu_hot": {"type": ["boolean", "null"]},
            "tools": {
                "type": "array",
                "maxItems": 96,
                "items": _closed(
                    {
                        "tool": TOOL,
                        "application": {"type": "string", "enum": APPLICATION_STATES},
                        "pool_load": {
                            "type": ["string", "null"],
                            "enum": ["idle", "busy", "full", None],
                        },
                    },
                    ["tool", "application", "pool_load"],
                ),
            },
        },
        ["state", "emergency_stop", "gpu_hot", "tools"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

JOB_STATES = ["queued", "running", "retry_wait", "cancel_requested", "succeeded", "failed",
              "canceled", "timed_out"]  # fmt: skip
LIST_MY_JOBS = CapabilityDefinition(
    name="list_my_jobs",
    version="0.1.0",
    description=(
        "Your own jobs, newest first (at most 50): the tool, its state, when it was made and last "
        "changed, attempts and a failure code. Never a request or a result: get_job_result."
    ),
    input_schema=_closed({"state": {"type": "string", "enum": ["active", "finished", "all"]}}, []),
    output_schema=_closed(
        {
            "jobs": {
                "type": "array",
                "maxItems": 50,
                "items": _closed(
                    {
                        "job_id": {"type": "string", "pattern": "^job-[0-9a-f]{32}$"},
                        "tool": TOOL,
                        "state": {"type": "string", "enum": JOB_STATES},
                        "created_at": TIME,
                        "updated_at": TIME,
                        "attempts": {"type": "integer", "minimum": 0},
                        "error_code": {
                            "type": ["string", "null"],
                            "pattern": "^[a-z][a-z0-9_]{0,47}$",
                        },
                    },
                    [
                        "job_id",
                        "tool",
                        "state",
                        "created_at",
                        "updated_at",
                        "attempts",
                        "error_code",
                    ],
                ),
            }
        },
        ["jobs"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
APPROVAL_KINDS = ["workflow", "code_change", "notification", "browser_task", "browser_action",
                  "other"]  # fmt: skip
APPROVAL_STATES = ["pending", "approved", "denied", "expired", "used"]
LIST_MY_APPROVALS = CapabilityDefinition(
    name="list_my_approvals",
    version="0.1.0",
    description=(
        "Your own approval requests, newest first (at most 50): what kind, what for, and whether "
        "the owner approved or denied them, they expired or they were used. The owner decides "
        "with pelctl; this only shows."
    ),
    input_schema=NO_ARGUMENTS,
    output_schema=_closed(
        {
            "approvals": {
                "type": "array",
                "maxItems": 50,
                "items": _closed(
                    {
                        "approval_id": {"type": "string", "pattern": "^apr-[0-9a-f]{32}$"},
                        "kind": {"type": "string", "enum": APPROVAL_KINDS},
                        "subject": {
                            "type": ["string", "null"],
                            "pattern": "^[a-z][a-z0-9_.-]{0,63}$",
                        },
                        "state": {"type": "string", "enum": APPROVAL_STATES},
                        "requested_at": TIME,
                        "expires_at": TIME,
                        "decided_at": {"type": ["string", "null"], "format": "date-time"},
                        "uses": {"type": "integer", "minimum": 0},
                        "max_uses": {"type": "integer", "minimum": 1},
                    },
                    [
                        "approval_id",
                        "kind",
                        "subject",
                        "state",
                        "requested_at",
                        "expires_at",
                        "decided_at",
                        "uses",
                        "max_uses",
                    ],
                ),
            }
        },
        ["approvals"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

SELF_SERVICE_CAPABILITIES: tuple[CapabilityDefinition, ...] = (
    GET_MY_PERMISSIONS, GET_DISCLOSURE_STATUS, VERIFY_RECEIPT, LIST_MODELS, GET_MODEL_STATUS,
    GET_SYSTEM_STATUS, LIST_MY_JOBS, LIST_MY_APPROVALS,  # W4 (ADR-0039): history and approvals
)  # fmt: skip
