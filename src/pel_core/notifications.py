"""Notifications to the owner's own Telegram chat (E5b, ADR-0027).

There is one recipient: the chat in the owner's egress file. The bot token is an owner-only
secret file, sent only inside the path of requests to ``api.telegram.org`` (which the egress
audit never records).

Two ways a message is sent:
- **``send_agent_notification``**, a tool. Its exact text needs an approval bound to it (the
  owner reads the text in ``pelctl approvals`` and decides). It then runs as a write job, so
  revocation or cancellation before it runs stops it.
- **A workflow node** (``notify``), pre-approved with the workflow's standing approval. Its text
  may only be L0 or L1: fixed text, or text derived from the approved public feeds
  (``WorkflowEngine``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.approvals import ApprovalStore
from pel_core.egress import EgressClient, EgressRefused
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools
from pel_core.guard import parse_arguments
from pel_core.jobs.ask import Owners
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.schemas._base import sha256_hex, stable_json

SEND_NOTIFICATION = "send_agent_notification"
MAX_TEXT = 1000
_TOKEN = re.compile(r"^[0-9]{5,12}:[A-Za-z0-9_-]{30,64}$")
DESTINATION = "owner_telegram"


class NotifyError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class TelegramNotifier:
    def __init__(self, egress: EgressClient, token_file: Path, chat_id: int | None) -> None:
        self._egress = egress
        self._token_file = token_file
        self._chat_id = chat_id

    @property
    def ready(self) -> bool:
        return self._chat_id is not None and self._token_file.is_file()

    def send(self, text: str) -> int:
        """Send ``text`` to the owner's chat; the message id. Raises NotifyError."""
        if not self.ready or not 0 < len(text) <= MAX_TEXT:
            raise NotifyError("not_configured" if not self.ready else "bad_text")
        token = self._token_file.read_text().strip()
        if not _TOKEN.match(token):
            raise NotifyError("bad_token")
        body = json.dumps({"chat_id": self._chat_id, "text": text,
                           "disable_web_page_preview": True}).encode()  # fmt: skip
        try:
            reply = self._egress.request("telegram", method="POST", suffix=f"{token}/sendMessage",
                                         body=body)  # fmt: skip
        except EgressRefused as refused:
            raise NotifyError(f"egress_{refused.reason}") from None
        finally:
            token = ""
        try:
            answer = json.loads(reply.body)
        except ValueError:
            raise NotifyError("bad_reply") from None
        if reply.status != 200 or not isinstance(answer, Mapping) or answer.get("ok") is not True:
            raise NotifyError(f"telegram_{reply.status}")
        message = answer.get("result", {}).get("message_id")
        return int(message) if isinstance(message, int) else 0


def text_digest(text: str, ctx: TrustedContext) -> str:
    """What an approval to send exactly ``text`` to the owner's chat is bound to."""
    bound = {
        "kind": SEND_NOTIFICATION,
        "destination": DESTINATION,
        "text": text,
        "owner": [ctx.tenant_id, ctx.user_id, ctx.agent_id],
    }
    return str(sha256_hex(stable_json(bound)))


class NotifyRequest(Contract):
    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT)]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class NotificationTools:
    def __init__(
        self, jobs: JobTools, approvals: ApprovalStore, ready: Callable[[], bool], owner: str
    ) -> None:
        self._jobs = jobs
        self._approvals = approvals
        self._ready = ready
        self._owner = owner
        """The one person whose chat this is (owner egress file)."""

    def send_agent_notification(self, ctx: TrustedContext, arguments: Any) -> dict[str, JsonValue]:
        """prepare → the owner approves the exact text → send, as a write job."""
        request = parse_arguments(NotifyRequest, arguments, max_bytes=4_000)
        if ctx.user_id != self._owner or ctx.agent_id is not None:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)  # not yours
        if not self._ready():
            raise PelError(ErrorCode.NOT_INSTALLED, ReasonCode.UNREGISTERED_CAPABILITY)
        digest = text_digest(request.text, ctx)
        state = self._approvals.state(ctx, digest)
        if state.usable is None:
            if state.denied:
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.APPROVAL_DENIED)
            pending = state.pending or self._approvals.request(
                ctx, digest, {"action": SEND_NOTIFICATION, "destination": DESTINATION,
                              "text": request.text},  # the approver reads the exact text
            )  # fmt: skip
            raise PelError(
                ErrorCode.APPROVAL_REQUIRED, ReasonCode.APPROVAL_PENDING, review_id=pending
            )
        return self._jobs.submit_job(
            ctx, SEND_NOTIFICATION, {"text": request.text, "approval_id": state.usable},
            request.wait_seconds, side_effect="external_effect",
            idempotency_key=f"notify_{state.usable[4:36]}",
        )  # fmt: skip


class SendNotification:
    """The ``send_agent_notification`` job: re-checks the owner and the approval, then sends."""

    def __init__(
        self,
        owners: Owners,
        approvals: ApprovalStore,
        notifier: TelegramNotifier,
        record: Callable[[TrustedContext, str, str], None],
        owner: str,
        permits: Callable[[TrustedContext, str], bool | None],
    ) -> None:
        self._permits = permits
        self._owner = owner
        self._owners = owners
        self._approvals = approvals
        self._notifier = notifier
        self._record = record

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        text, approval = job.request.get("text"), job.request.get("approval_id")
        if not isinstance(text, str) or not isinstance(approval, str):
            raise HandlerFailed("bad_inputs")
        ctx = self._owners.resolve_job_owner(
            user_id=job.user_id, tenant_id=job.tenant_id, agent_id=job.agent_id,
            client_id=job.client_id, grant_id=job.grant_id, job_id=job.id, until=job.deadline,
        )  # fmt: skip
        if ctx is None or ctx.user_id != self._owner or ctx.agent_id is not None:
            raise HandlerFailed("not_authorized")
        if self._permits(ctx, SEND_NOTIFICATION) is not True:  # policy at the moment of sending
            self._record(ctx, SEND_NOTIFICATION, "denied")
            raise HandlerFailed("not_authorized")
        digest = text_digest(text, ctx)
        if not (
            self._approvals.valid_for(approval, ctx, digest, job.id)
            or self._approvals.consume(approval, ctx, digest, job.id)
        ):
            self._record(ctx, SEND_NOTIFICATION, "denied")
            raise HandlerFailed("approval_invalid")
        if should_cancel():
            raise Canceled
        try:
            message = self._notifier.send(text)
        except NotifyError as error:
            self._record(ctx, SEND_NOTIFICATION, "error")
            raise HandlerFailed(error.reason[:40]) from None
        self._record(ctx, SEND_NOTIFICATION, "allowed")
        return {"sent": True, "message_id": message, "destination": DESTINATION}
