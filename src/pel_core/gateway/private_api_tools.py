"""Handlers for ``list_private_apis`` and ``invoke_private_api`` (ADR-0052)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.approvals import ApprovalStore
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.private_api.call import (
    INVOKE_PRIVATE_API,
    call_digest,
    may_use,
    read_parameters,
)
from pel_core.private_api.config import PrivateApi, PrivateApiError, canonical
from pel_core.registry.private_api import MAX_PARAMETER_CHARS
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

Payload = dict[str, JsonValue]
MAX_APPROVED_CHARS = 4_000
"""An owner reads the whole call before approving it."""


class _NoArguments(Contract):
    pass


class InvokeRequest(Contract):
    api: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")]
    action: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")]
    parameters_json: Annotated[str, Field(min_length=2, max_length=MAX_PARAMETER_CHARS)] = "{}"
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


def _denied() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


def _invalid() -> PelError:
    return PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)


class PrivateApiTools:
    def __init__(
        self, jobs: JobTools, apis: Mapping[str, PrivateApi], approvals: ApprovalStore
    ) -> None:
        self._jobs = jobs
        self._apis = apis
        self._approvals = approvals

    def list_private_apis(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        return {"apis": [
            {"api": a.id, "display_name": a.display_name, "description": a.description,
             "label": a.label, "actions": [
                 {"action": x.id, "description": x.description,
                  "needs_approval": x.effect == "write",
                  "parameters_schema": json.dumps(x.input_schema, sort_keys=True)}
                 for x in a.actions]}
            for a in self._apis.values() if ctx.agent_id is None and may_use(a, ctx)
        ]}  # fmt: skip

    def only_reads(self, ctx: TrustedContext, api_id: str, action_id: str) -> bool | None:
        """Whether this action needs no approval; None unless the caller may use it."""
        api = self._apis.get(api_id)
        action = None if api is None else api.action(action_id)
        if ctx.agent_id is not None or api is None or action is None or not may_use(api, ctx):
            return None
        return action.effect == "read"

    def invoke_private_api(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(InvokeRequest, arguments, max_bytes=40_000)
        api = self._apis.get(request.api)
        action = None if api is None else api.action(request.action)
        if ctx.agent_id is not None or api is None or action is None or not may_use(api, ctx):
            raise _denied()  # an application of other people looks like none
        parameters = read_parameters(api, action.id, request.parameters_json)
        if parameters is None:
            raise _invalid()
        try:
            action.target(parameters)
        except PrivateApiError:
            raise _invalid() from None
        text = canonical(parameters)
        wanted = {"api": api.id, "action": action.id, "parameters_json": text,
                  "api_digest": api.digest}  # fmt: skip
        if action.effect == "read":
            return self._jobs.submit_job(ctx, INVOKE_PRIVATE_API, wanted, request.wait_seconds,
                                         side_effect="private_write")  # fmt: skip
        if len(text) > MAX_APPROVED_CHARS:
            raise _invalid()
        digest = call_digest(api, action.id, text, ctx)
        state = self._approvals.state(ctx, digest)
        if state.usable is None:
            if state.denied:
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.APPROVAL_DENIED)
            pending = state.pending or self._approvals.request(ctx, digest, {
                "action": INVOKE_PRIVATE_API, "api": api.id, "api_name": api.display_name,
                "api_digest": api.digest, "call": action.id, "method": action.method,
                "what_it_does": action.description, "parameters": text,
            })  # fmt: skip
            raise PelError(
                ErrorCode.APPROVAL_REQUIRED, ReasonCode.APPROVAL_PENDING, review_id=pending
            )
        return self._jobs.submit_approved(
            ctx, INVOKE_PRIVATE_API, {**wanted, "approval_id": state.usable},
            request.wait_seconds, side_effect="private_write",
            key=f"api_{state.usable[4:36]}",
        )  # fmt: skip
