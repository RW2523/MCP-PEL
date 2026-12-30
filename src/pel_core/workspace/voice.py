"""The workspace's side of a voice session (A1, ADR-0050).

Three calls for the person's own signed-in page: which voice session is running, one recording to
write down, one text to speak. The sound is held in memory for the turn only, never stored or
logged. The words go back to the page, which shows them and sends them as an ordinary message:
nothing here can start work, call a tool or decide an approval.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

import anyio
from pydantic import Field, ValidationError
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import BaseRoute, Route

from pel_core.audit.log import AuditEvent, AuditSink, new_event_id
from pel_core.clock import Clock
from pel_core.media import WAV, MediaRefused, check_wav
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.speech.live import (
    MAX_SPEAK_CHARS,
    MAX_TURN_BYTES,
    MAX_TURN_SECONDS,
    LiveVoice,
    TurnRefused,
)
from pel_core.vision.live import owner_of
from pel_core.web.body import INVALID, has_nul, load_json, read_limited
from pel_core.web.signin import SECURITY_HEADERS, error, json_response

VOICE_ACTION = "workspace_voice"
VOICE_TOOL = "start_voice_session"
TURN_STATUS = {"not_found": 404, "busy": 409, "ended": 410, "timeout": 504}

Guard = Callable[[Any], Callable[[Request], Awaitable[Response]]]


class SpeakTurn(Contract):
    text: Annotated[str, Field(min_length=1, max_length=MAX_SPEAK_CHARS)]
    speed_percent: Annotated[int, Field(ge=70, le=130)] = 100


class Permits(Protocol):
    def permits(self, ctx: TrustedContext, name: str) -> bool | None: ...


@dataclass
class VoiceApi:
    live: LiveVoice
    service: Permits
    audit: AuditSink
    clock: Clock

    def _record(self, ctx: TrustedContext, outcome: Literal["allowed", "denied"],
                reason: ReasonCode | None = None) -> None:  # fmt: skip
        self.audit.record(
            AuditEvent(
                event_id=new_event_id(), at=self.clock(), action="call", outcome=outcome,
                user_id=ctx.user_id, tenant_id=ctx.tenant_id, client_id=ctx.client_id,
                session_id=ctx.session_id, capability=VOICE_ACTION,
                error_code=None if outcome == "allowed" else ErrorCode.POLICY_DENIED,
                reason=reason,
            )
        )  # fmt: skip

    def _may(self, ctx: TrustedContext) -> bool:
        """Voice is used under the same permission as starting a session, asked each time."""
        if self.service.permits(ctx, VOICE_TOOL) is True:
            return True
        self._record(ctx, "denied", ReasonCode.NO_MATCHING_POLICY)
        return False

    def sessions(self, request: Request, ctx: TrustedContext) -> Response:
        return json_response({"sessions": self.live.sessions(owner_of(ctx))})

    async def listen(self, request: Request, ctx: TrustedContext) -> Response:
        if not await anyio.to_thread.run_sync(self._may, ctx):
            return error("forbidden", 403)
        body = await read_limited(request, MAX_TURN_BYTES)
        if body is None:
            return error("too_large", 413)
        session_id = request.path_params["session_id"]

        def turn() -> Response:
            try:
                wav, info = check_wav(body)
            except MediaRefused:
                return error("not_sound", 415)
            if info.seconds > MAX_TURN_SECONDS:
                return error("too_long", 413)
            try:
                heard = self.live.listen(session_id, owner_of(ctx), wav)
            except TurnRefused as refused:
                return self._refused(ctx, refused)
            self._record(ctx, "allowed")
            return json_response({"text": heard.text, "seconds": heard.seconds})

        return await anyio.to_thread.run_sync(turn)

    async def speak(self, request: Request, ctx: TrustedContext) -> Response:
        if not await anyio.to_thread.run_sync(self._may, ctx):
            return error("forbidden", 403)
        raw = await read_limited(request, 6 * MAX_SPEAK_CHARS + 200)
        if raw is None:
            return error("too_large", 413)
        body = load_json(raw)
        if body is INVALID or has_nul(body):
            return error("invalid", 422)
        try:
            wanted = SpeakTurn.model_validate(body)
        except ValidationError:
            return error("invalid", 422)
        session_id = request.path_params["session_id"]

        def turn() -> Response:
            try:
                spoken = self.live.speak(
                    session_id, owner_of(ctx), wanted.text, wanted.speed_percent
                )
            except TurnRefused as refused:
                return self._refused(ctx, refused)
            self._record(ctx, "allowed")
            return Response(spoken.wav, media_type=WAV,
                            headers={**SECURITY_HEADERS, "Cache-Control": "no-store"})  # fmt: skip

        return await anyio.to_thread.run_sync(turn)

    def _refused(self, ctx: TrustedContext, refused: TurnRefused) -> Response:
        code = str(refused)
        if code == "not_found":  # someone else's session looks like none
            self._record(ctx, "denied", ReasonCode.INVALID_INPUT)
        return error(code if code in TURN_STATUS else "speech_failed", TURN_STATUS.get(code, 502))

    def routes(self, api: str, read: Guard, write: Guard, limited: Callable[[Any], Any]
               ) -> list[BaseRoute]:  # fmt: skip
        one = f"{api}/voice/{{session_id:str}}"
        return [
            Route(f"{api}/voice", limited(read(self.sessions))),
            Route(f"{one}/listen", limited(write(self.listen)), methods=["POST"]),
            Route(f"{one}/speak", limited(write(self.speak)), methods=["POST"]),
        ]
