"""The talking half of the VoiceChat test (ADR-0062). It runs inside the experiment's container, where a
WebSocket library exists; ``tools/voicechat_test.py`` starts it and judges what it prints.

stdin: one JSON plan. stdout: one JSON line for each turn. Input is made-up speech as 16 kHz PCM. It is
sent at the speed of talking, silence included, as an open microphone would.
"""

# ruff: noqa: E501 - test sentences and plans stay on one line

from __future__ import annotations

import array
import asyncio
import base64
import json
import sys
import time
from typing import Any

import websockets

FRAME = 2560  # 80 ms of 16 kHz PCM16
TICK = 0.08
AUDIBLE = 330  # about -40 dBFS: the server also sends silence, which nobody hears
VAD_FRAMES = 3  # a real microphone page notices the start or end of speech after about 240 ms


def audible(pcm: bytes) -> bool:
    return max(map(abs, array.array("h", pcm[: len(pcm) // 2 * 2])), default=0) > AUDIBLE


class Talk:
    def __init__(self, socket: Any, answers: dict[str, str]) -> None:
        self.socket, self.answers = socket, answers
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.events: asyncio.Queue[tuple[float, dict[str, Any]]] = asyncio.Queue()
        self.turn = 0
        self.marks: dict[str, float] = {}
        self.late = 0.0  # worst delay of our own sending: a slow client would spoil the figures

    async def send(self, kind: str, **more: Any) -> None:
        await self.socket.send(json.dumps({"type": kind, **more}))

    async def microphone(self) -> None:
        started, n = time.monotonic(), 0
        while True:
            audio = bytes(FRAME)
            while not self.queue.empty():
                kind, value = self.queue.get_nowait()
                if kind == "frame":
                    audio = value
                    break
                if kind == "mark":
                    self.marks[value] = time.monotonic()
                else:
                    await self.send(f"input_audio_buffer.{kind}", event_id=f"{kind}-{value}",
                                    client_turn_id=value)  # fmt: skip
            await self.send("input_audio_buffer.append", event_id=f"a{n}", encoding="pcm16",
                            sample_rate=16000, channels=1,
                            audio=base64.b64encode(audio).decode())  # fmt: skip
            n += 1
            wait = started + n * TICK - time.monotonic()
            self.late = max(self.late, -wait)
            await asyncio.sleep(max(0.0, wait))

    async def listen(self) -> None:
        async for raw in self.socket:
            await self.events.put((time.monotonic(), json.loads(raw)))

    def say(self, pcm: bytes) -> int:
        self.turn += 1
        pcm += bytes(-len(pcm) % FRAME)
        frames = [pcm[i : i + FRAME] for i in range(0, len(pcm), FRAME)]
        self.queue.put_nowait(("mark", f"speak{self.turn}"))
        for n, frame in enumerate(frames):
            if n == min(VAD_FRAMES, len(frames) - 1):
                self.queue.put_nowait(("turn_start", self.turn))
            self.queue.put_nowait(("frame", frame))
        self.queue.put_nowait(("mark", f"end{self.turn}"))
        for _ in range(VAD_FRAMES):
            self.queue.put_nowait(("frame", bytes(FRAME)))
        self.queue.put_nowait(("commit", self.turn))
        return self.turn

    async def answer(
        self, turn: int, interrupt: bytes | None = None, limit: float = 60
    ) -> dict[str, Any]:
        """Collect one answer. With ``interrupt``, talk over it after 1.5 s of its sound."""
        got: dict[str, Any] = {"heard": "", "text": "", "calls": [], "audio": b"", "errors": []}
        first = last = None
        until = time.monotonic() + limit + 90  # talking itself takes time too
        calls = over = 0
        while time.monotonic() < until:
            try:
                at, event = await asyncio.wait_for(self.events.get(), until - time.monotonic())
            except TimeoutError:
                break
            kind = event.get("type", "")
            if kind == "conversation.item.input_audio_transcription.delta":
                got["heard"] += str(event.get("delta") or "")
            elif kind == "response.output_text.delta" and not over:
                got["text"] += str(event.get("delta") or "")
            elif kind == "response.output_audio.delta":
                sound = base64.b64decode(event["delta"])
                loud = audible(sound)
                if over:
                    last = at if loud else last
                else:
                    first = first or (at if loud else None)
                    got["audio"] += sound
                if interrupt and not over and first and at - first > 1.5:
                    over = self.say(interrupt)
            elif kind == "response.function_call_arguments.done":
                calls += 1
                got["calls"].append(
                    {"name": event.get("name"), "arguments": event.get("arguments")}
                )
                await self.send("conversation.item.create", event_id=f"f{turn}-{calls}", item={
                    "type": "function_call_output", "call_id": event.get("call_id"),
                    "output": self.answers.get(str(event.get("name")), '{"status":"done"}')})  # fmt: skip
            elif kind == "error":
                got["errors"].append(str(event.get("code")))
                if event.get("fatal"):
                    break
            elif kind == "session.closed":
                got["errors"].append("closed")
                break
            elif kind == "response.done":
                got["status"] = event.get("status")
                if over or not self.pending(got):
                    break
        spoken = self.marks.get(f"end{turn}")
        got["first_sound"] = round(first - spoken, 3) if first and spoken else None
        if over:
            began = self.marks.get(f"speak{over}")
            got["quiet_after"] = round(last - began, 3) if last and began else 0.0
            got["over"] = over
        return got

    @staticmethod
    def pending(got: dict[str, Any]) -> bool:
        """A tool was called and nothing was said about it yet."""
        return bool(got["calls"]) and not got["text"].strip()


async def main() -> None:
    plan = json.load(sys.stdin)
    async with websockets.connect("ws://127.0.0.1:8786/v1/realtime", open_timeout=30,
                                  ping_interval=None, max_size=16 * 1024 * 1024) as socket:  # fmt: skip
        created = json.loads(await socket.recv())
        talk = Talk(socket, plan.get("tool_answers", {}))
        await talk.send("session.update", session={"protocol_version": 3,
                        "instructions": plan["instructions"], "tools": plan.get("tools", [])})  # fmt: skip
        while (event := json.loads(await asyncio.wait_for(socket.recv(), 120)))[
            "type"
        ] != "session.updated":
            if event["type"] == "error":
                raise SystemExit(f"session refused: {event.get('code')}")
        print(json.dumps({"protocol": created.get("protocol")}), flush=True)
        jobs = [asyncio.create_task(talk.microphone()), asyncio.create_task(talk.listen())]
        try:
            for item in plan["turns"]:
                turn = talk.say(base64.b64decode(item["pcm"]))
                over = base64.b64decode(item["interrupt"]) if item.get("interrupt") else None
                got = await talk.answer(turn, over, item.get("limit", 60))
                if over and got.get("over"):  # let the answer to the interruption finish
                    second = await talk.answer(got["over"])
                    got["after"] = {k: second[k] for k in ("text", "first_sound", "errors")}
                got["audio"] = base64.b64encode(got["audio"]).decode()
                print(
                    json.dumps({"id": item["id"], **got, "late": round(talk.late, 3)}), flush=True
                )
                if "closed" in got["errors"]:
                    break
                await asyncio.sleep(0.8)
            await talk.send("session.stop")
            await asyncio.sleep(0.5)
        finally:
            for job in jobs:
                job.cancel()


asyncio.run(main())
