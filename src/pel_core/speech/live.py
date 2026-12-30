"""Turn-based voice sessions (A1, ADR-0050): sound in memory only.

A session is a ``voice_session`` job. The person's own signed-in workspace page sends one turn at
a time: a recording to be written down (``listen``), or text to be spoken (``speak``).
``LiveVoice`` holds at most one unfinished turn per session, in memory; the sound, the words and
the spoken answer are dropped as soon as the page has received them, and nothing of a turn is ever
stored or logged.

**A voice session cannot do anything else.** It has no tools and starts no work: the page shows the
person the words and sends them as an ordinary message, so an instruction that was spoken goes
through the same policy, approvals and release checks as one that was typed.

It ends at its lifetime (at most 10 minutes), after two minutes without a turn, on Stop, when the
grant ends or is revoked (checked every few seconds and before every turn), and on the owner's
emergency stop.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.speech.engine import Speech, SpeechCanceled, SpeechFailed, Spoken, Transcript
from pel_core.vision.live import Owner, owner_of

if TYPE_CHECKING:
    from pel_core.jobs.ask import Owners
    from pel_core.jobs.grants import SignedGrant
    from pel_core.jobs.store import Job
    from pel_core.schemas import TrustedContext

VOICE_SESSION = "voice_session"
MAX_MINUTES = 10
IDLE_SECONDS = 120.0
RECHECK_SECONDS = 5.0
MAX_TURN_SECONDS = 60
MAX_TURN_BYTES = 44 + MAX_TURN_SECONDS * 48_000 * 2
"""A minute of mono sound at the highest rate accepted."""
MAX_SPEAK_CHARS = 1_500
TURN_TIMEOUT = 90.0

Kind = Literal["listen", "speak"]


class TurnRefused(Exception):
    """``not_found`` (no such session, or not this person's), ``busy``, ``ended``, ``timeout`` or
    the speech step's own code."""


@dataclass
class _Turn:
    kind: Kind
    sound: bytes = b""
    text: str = ""
    speed_percent: int = 100
    done: threading.Event = field(default_factory=threading.Event)
    answer: Transcript | Spoken | None = None
    error: str = "ended"

    def finish(self, answer: Transcript | Spoken | None, error: str = "") -> None:
        self.sound, self.text = b"", ""  # nothing keeps what was said
        self.answer, self.error = answer, error
        self.done.set()


@dataclass
class _Session:
    owner: Owner
    voice: str
    ends_at: float
    turn: _Turn | None = None
    turns: int = 0


class LiveVoice:
    """The gateway's voice sessions, shared by the workspace's endpoints and the session jobs
    (both run in the gateway process). Thread-safe."""

    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()
        self._monotonic = monotonic

    def open(self, session_id: str, owner: Owner, voice: str, seconds: float) -> None:
        with self._lock:
            self._sessions[session_id] = _Session(owner, voice, self._monotonic() + seconds)

    def close(self, session_id: str) -> None:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is not None and session.turn is not None:
            session.turn.finish(None, "ended")

    def sessions(self, owner: Owner) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {"session_id": sid, "voice": s.voice, "turns": s.turns,
                 "seconds_left": max(0, round(s.ends_at - self._monotonic()))}
                for sid, s in self._sessions.items() if s.owner == owner
            ]  # fmt: skip

    def _ask(self, session_id: str, owner: Owner, turn: _Turn) -> Transcript | Spoken:
        """Hand one turn to the session's job and wait for its answer."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.owner != owner:
                raise TurnRefused("not_found")
            if session.turn is not None:
                raise TurnRefused("busy")
            session.turn = turn
        finished = turn.done.wait(TURN_TIMEOUT)
        with self._lock:
            if session.turn is turn:
                session.turn = None
        answer, turn.answer = turn.answer, None
        if not finished:
            raise TurnRefused("timeout")
        if answer is None:
            raise TurnRefused(turn.error or "failed")
        return answer

    def listen(self, session_id: str, owner: Owner, wav: bytes) -> Transcript:
        answer = self._ask(session_id, owner, _Turn("listen", sound=wav))
        assert isinstance(answer, Transcript)  # noqa: S101 - the job answers a turn in kind
        return answer

    def speak(self, session_id: str, owner: Owner, text: str, speed_percent: int) -> Spoken:
        answer = self._ask(
            session_id, owner, _Turn("speak", text=text, speed_percent=speed_percent)
        )
        assert isinstance(answer, Spoken)  # noqa: S101 - the job answers a turn in kind
        return answer

    def waiting(self, session_id: str) -> _Turn | None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.turn is None or session.turn.done.is_set():
                return None
            session.turns += 1
            return session.turn

    def turns(self, session_id: str) -> int:
        with self._lock:
            session = self._sessions.get(session_id)
            return 0 if session is None else session.turns


class VoiceSession:
    """The ``voice_session`` job handler."""

    def __init__(
        self, speech: Speech, owners: Owners, live: LiveVoice, *,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:  # fmt: skip
        self._speech = speech
        self._owners = owners
        self._live = live
        self._monotonic = monotonic
        self._sleep = sleep

    def _owner(self, job: Job) -> TrustedContext:
        ctx = self._owners.resolve_job_owner(
            user_id=job.user_id, tenant_id=job.tenant_id, agent_id=job.agent_id,
            client_id=job.client_id, grant_id=job.grant_id, job_id=job.id, until=job.deadline,
        )  # fmt: skip
        if ctx is None:
            raise HandlerFailed("not_authorized")
        return ctx

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        minutes, voice = job.request.get("minutes", 5), str(job.request.get("voice"))
        if not isinstance(minutes, int) or not 1 <= minutes <= MAX_MINUTES:
            raise HandlerFailed("bad_inputs")
        ctx = self._owner(job)
        started = checked = active = self._monotonic()
        ended = "time_limit"
        self._live.open(job.id, owner_of(ctx), voice, minutes * 60)
        try:
            while (now := self._monotonic()) - started <= minutes * 60:
                if should_cancel():
                    raise Canceled
                if now - active > IDLE_SECONDS:
                    ended = "idle"
                    break
                if now - checked >= RECHECK_SECONDS:
                    self._owner(job)  # revocation, expiry or a removed role ends the session
                    checked = now
                turn = self._live.waiting(job.id)
                if turn is None:
                    self._sleep(0.05)
                    continue
                self._owner(job)  # and before every turn
                self._take(turn, voice, should_cancel)
                active = self._monotonic()
            return {"turns": self._live.turns(job.id), "ended": ended}
        finally:
            self._live.close(job.id)

    def _take(self, turn: _Turn, voice: str, should_cancel: Callable[[], bool]) -> None:
        try:
            if turn.kind == "listen":
                turn.finish(self._speech.transcribe(turn.sound, should_cancel))
            else:
                turn.finish(self._speech.speak(turn.text, voice, turn.speed_percent, should_cancel))
        except SpeechCanceled:
            turn.finish(None, "ended")
            raise Canceled from None
        except SpeechFailed as failed:  # one bad recording does not end the session
            turn.finish(None, str(failed))
