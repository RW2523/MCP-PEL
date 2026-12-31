"""The ``invoke_private_api`` job (ADR-0052): one call to a reviewed action of an application on
this computer, in a confined step that can reach that application's port and nothing else.

A read runs at once. A write uses up one approval of exactly this call (file, action, parameters,
person) and is sent at most once: if its answer is lost, the job says that the outcome is unknown.
Of the answer only the reviewed fields are kept.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jsonschema import Draft202012Validator

from pel_core.approvals import ApprovalStore, plan_digest
from pel_core.incidents import SecurityIncident
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.private_api.config import PrivateApi, PrivateApiError, canonical, only_declared
from pel_core.sandbox.runner import SandboxFailed, run_confined
from pel_core.sandbox.scope import user_scopes_available
from pel_core.secrets import SecretFileError, read_secret
from pel_core.structured import strict_json

if TYPE_CHECKING:
    from pel_core.jobs.ask import Owners
    from pel_core.jobs.grants import SignedGrant
    from pel_core.jobs.store import Job
    from pel_core.schemas import TrustedContext

INVOKE_PRIVATE_API = "invoke_private_api"
WORK_ROOT = Path.home() / ".local/share/mcp-pel/work/private-api"
STEP_MEMORY_MIB = 512
UNKNOWN_OUTCOMES = frozenset({
    "api_unknown_outcome", "timeout", "bad_output", "output_too_large", "api_answer_too_large",
    "api_answer_not_json",
})  # fmt: skip
"""After any of these a write may have been carried out."""


def call_digest(api: PrivateApi, action: str, parameters: str, ctx: TrustedContext) -> str:
    return plan_digest(f"private_api:{api.id}:{action}", api.digest,
                       {"parameters": parameters}, ctx)  # fmt: skip


def read_parameters(api: PrivateApi, action_id: str, text: str) -> dict[str, Any] | None:
    """The parameters if they follow the reviewed schema, otherwise None."""
    action = api.action(action_id)
    try:
        given = strict_json(text)
    except ValueError:
        return None
    if (action is None or not isinstance(given, dict)
            or not Draft202012Validator(action.input_schema).is_valid(given)):  # fmt: skip
        return None
    return given


class InvokePrivateApi:
    def __init__(
        self,
        *,
        apis: Mapping[str, PrivateApi],
        owners: Owners,
        approvals: ApprovalStore,
        permits: Callable[[TrustedContext, str], bool | None],
        secrets_dir: Path,
        work_root: Path = WORK_ROOT,
        runner: Callable[..., dict[str, Any]] = run_confined,
    ) -> None:
        self._apis = apis
        self._owners = owners
        self._approvals = approvals
        self._permits = permits
        self._secrets = secrets_dir
        self._work = work_root
        self._run = runner

    def _authority(self, job: Job, api: PrivateApi) -> TrustedContext:
        ctx = self._owners.resolve_job_owner(
            user_id=job.user_id, tenant_id=job.tenant_id, agent_id=job.agent_id,
            client_id=job.client_id, grant_id=job.grant_id, job_id=job.id, until=job.deadline,
        )  # fmt: skip
        if (ctx is None or ctx.agent_id is not None or not may_use(api, ctx)
                or self._permits(ctx, INVOKE_PRIVATE_API) is not True):  # fmt: skip
            raise HandlerFailed("not_authorized")
        return ctx

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        api = self._apis.get(str(job.request.get("api")))
        text = str(job.request.get("parameters_json"))
        action = None if api is None else api.action(str(job.request.get("action")))
        if api is None or action is None or job.request.get("api_digest") != api.digest:
            raise HandlerFailed("api_changed")  # the reviewed file is no longer the one asked for
        parameters = read_parameters(api, action.id, text)
        if parameters is None:
            raise HandlerFailed("bad_inputs")
        ctx = self._authority(job, api)
        key, headers = "", {}
        try:
            path, body = action.target(parameters)
            if api.credential is not None:
                key = read_secret(self._secrets, api.credential.file)
                headers = api.credential.headers(key)
        except PrivateApiError:
            raise HandlerFailed("bad_inputs") from None
        except (SecretFileError, OSError):
            raise HandlerFailed("credential_unavailable") from None
        if not user_scopes_available():
            raise HandlerFailed("step_unavailable")
        if should_cancel():
            raise Canceled
        write = action.effect == "write"
        if write:
            approval = str(job.request.get("approval_id"))
            digest = call_digest(api, action.id, canonical(parameters), ctx)
            if not self._approvals.consume(approval, ctx, digest, job.id):
                raise HandlerFailed("approval_invalid")
        self._work.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            answer = self._run(
                ["pel_core.sandbox.api_step", "--port", str(api.port)],
                {"method": action.method, "path": path, "body": body, "headers": headers,
                 "timeout": api.timeout_seconds},
                work_root=self._work, memory_mib=STEP_MEMORY_MIB, cpu_seconds=30, max_tasks=16,
                cgroup=True, timeout_seconds=api.timeout_seconds + 15,
                # A write already sent cannot be called back: its answer is worth waiting for.
                should_cancel=(lambda: False) if write else should_cancel,
            )  # fmt: skip
        except SandboxFailed as failed:
            code = str(failed)
            if code == "canceled":
                raise Canceled from None
            if code == "confinement_failed":
                raise SecurityIncident("confinement_failed", "private_api") from None
            if write and code in UNKNOWN_OUTCOMES:
                raise HandlerFailed("api_unknown_outcome") from None
            raise HandlerFailed(code[:48]) from None
        self._authority(job, api)  # still allowed to see the answer
        data, left_out = _data(answer.get("body"), action.output_schema, key, write)
        return {
            "api": api.id, "action": action.id, "status": int(answer["status"]), "data": data,
            "fields_left_out": left_out, "label": api.label,
        }  # fmt: skip


def _data(body: Any, schema: dict[str, Any], key: str, write: bool) -> tuple[Any, bool]:
    """The reviewed fields. A write that happened never fails for the shape of its answer."""
    if body is None:
        return None, False
    if isinstance(body, list):
        body = {"items": body}
    data, left_out = only_declared(schema, body)
    if not Draft202012Validator(schema).is_valid(data):
        if write:
            return None, True
        raise HandlerFailed("api_answer_unexpected")
    shown = json.dumps(data, ensure_ascii=False)
    storable = "\\u0000" not in shown and shown.encode("utf-8", "ignore").decode() == shown
    if not storable or (key and key in shown):  # an application that repeats its own key
        if write:
            return None, True
        raise HandlerFailed("api_answer_unexpected")
    return data, left_out


def may_use(api: PrivateApi, ctx: TrustedContext) -> bool:
    return bool(ctx.roles & set(api.roles))
