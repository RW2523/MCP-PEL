"""The short test of the VoiceChat experiment (ADR-0062), with made-up speech only.

    python tools/voicechat_test.py prepare            # make the test sentences (no GPU)
    python tools/voicechat_test.py run PART [PART..]  # turns interrupt tools long minute

The server must run already (deploy/model-profiles/voicechat-11b.sh start). Each part waits until the
Spark is below 57 C and is cut off at 80 C: the container is stopped. Results and the sounds the model
made go to ~/.local/share/mcp-pel/voicechat-test (owner only). The pass marks are ADR-0062's.
"""

# ruff: noqa: E501 - test sentences and plans stay on one line

from __future__ import annotations

import base64
import io
import json
import re
import statistics
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any

import pel_core.jobs.worker  # noqa: F401  (first: the speech step needs the jobs package loaded)
from pel_core.media.wav import check_wav
from pel_core.speech.engine import SpeechEngine
from pel_core.system.heat import read_zone_celsius

NAME = "mcp-pel-voicechat"
DOCKER = "/usr/bin/docker"
OUT = Path.home() / ".local/share/mcp-pel/voicechat-test"
CLIENT = Path(__file__).with_name("voicechat_client.py")
START_BELOW, STOP_AT = 57, 80  # with the model loaded the board rests at 55
VOICES = ("us_heart", "us_michael")

TURNS = [
    "Hello, can you hear me?", "What is the capital of France?", "How many days are in a week?",
    "Tell me a fun fact about penguins.", "What colour do you get from blue and yellow?",
    "What is twelve plus thirty?", "Name three kinds of fruit.", "What is the opposite of cold?",
    "Why do leaves fall in autumn?", "Give me a word that rhymes with boat.",
    "Which planet is the largest?", "How do I make tea?", "What do bees make?",
    "Is a whale a fish?", "What is a good name for a small grey cat?", "How many legs does a spider have?",
    "What is the first month of the year?", "Say something kind.", "What do you call a baby dog?",
    "Thank you. Goodbye.",
]  # fmt: skip
LONG = [
    "Explain how a bicycle works, in about six sentences.", "Tell me a short story about a lighthouse keeper.",
    "Describe how bread is made, from flour to loaf.", "Explain why the sky is blue, and why it is red at sunset.",
    "Describe a walk through a forest in winter.", "Explain how a library is organised.",
    "Tell me how a sailing boat moves against the wind.", "Describe how to plant a small garden.",
    "Explain what happens when water boils.", "Tell me about the history of the postage stamp.",
]  # fmt: skip
OVER = "Stop please. What is two plus two?"
TOOLS: dict[str, tuple[str, str, list[str]]] = {
    "search_documents": ("Search the person's own documents for a topic.", "topic", [
        "Look in my documents for the holiday policy.", "Search my files for the meeting notes about the bridge.",
        "Find the paper about solar panels in my documents.", "Check my documents for anything about parking."]),
    "make_picture": ("Create a new picture from a description.", "description", [
        "Make me a picture of a red boat.", "Create an image of a cat on a wall.",
        "Draw a picture of a mountain at night.", "I would like a picture of a yellow bicycle."]),
    "show_work": ("Show what is still running or waiting for the person.", "filter", [
        "What jobs are still running?", "Is any of my work still waiting?",
        "Show me the tasks in progress.", "Has my work finished yet?"]),
    "ask_expert": ("Hand a hard question to the large model for careful thinking.", "question", [
        "Ask the expert to compare the two contracts.", "Please think this through with the expert, should we lease or buy?",
        "Hand this to the expert, how would you plan a data centre move?", "Let the expert review my budget idea."]),
    "stop_work": ("Stop a piece of work that is running.", "which", [
        "Stop the video that is being made.", "Cancel the running job.",
        "Please stop the picture you started.", "Abort the document search."]),
}  # fmt: skip
ANSWERS = {
    "search_documents": '{"found": 2, "first": "Synthetic guide, page 3"}', "make_picture": '{"status": "started"}',
    "show_work": '{"running": 1, "waiting": 0}', "ask_expert": '{"status": "started"}',
    "stop_work": '{"status": "stopped"}',
}  # fmt: skip
CHAT = "You are a friendly assistant. Answer in one or two short sentences."
DETAIL = "You are a friendly assistant. Answer fully, in six to eight sentences."
USE = ("You are an assistant with tools. When the person asks for something a tool does, call that tool once. "
       "Otherwise just answer. Keep answers to one sentence.")  # fmt: skip


def pcm16k(wav: bytes) -> bytes:
    """Mono PCM at 16 kHz (linear, good enough for a clean synthetic voice)."""
    import array

    with wave.open(io.BytesIO(wav)) as sound:
        rate = sound.getframerate()
        samples = array.array("h", sound.readframes(sound.getnframes()))
    count = len(samples) * 16000 // rate
    made = array.array("h", bytes(2 * count))
    for n in range(count):
        place = n * rate / 16000
        k = int(place)
        after = samples[min(k + 1, len(samples) - 1)]
        made[n] = int(samples[k] + (after - samples[k]) * (place - k))
    return made.tobytes()


def prepare() -> None:
    engine = SpeechEngine()
    folder = OUT / "sentences"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    said = [*TURNS, *LONG, OVER, *(s for _, _, lines in TOOLS.values() for s in lines)]
    for n, sentence in enumerate(said):
        target = folder / f"{key(sentence)}.pcm"
        if not target.exists():
            target.write_bytes(
                pcm16k(engine.speak(sentence, VOICES[n % 2], 100, lambda: False).wav)
            )
    print(f"{len(said)} sentences are ready")


def key(sentence: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", sentence.lower()).strip("-")[:80]


def sound(sentence: str) -> str:
    return base64.b64encode((OUT / "sentences" / f"{key(sentence)}.pcm").read_bytes()).decode()


def heat() -> float:
    now = read_zone_celsius()
    return float(now) if now is not None else 999.0  # unknown counts as too hot


def talk(plan: dict[str, Any]) -> tuple[list[dict[str, Any]], float]:
    """One session. Returns the answers and the hottest reading; stops the server at the limit."""
    while heat() >= START_BELOW:
        time.sleep(3)
    hottest, over = [0.0], threading.Event()

    def watch() -> None:
        while not over.wait(0.5):
            hottest[0] = max(hottest[0], heat())
            if hottest[0] >= STOP_AT:
                subprocess.run([DOCKER, "kill", NAME], check=False, capture_output=True)  # noqa: S603
                return

    guard = threading.Thread(target=watch, daemon=True)
    guard.start()
    try:
        ran = subprocess.run(  # noqa: S603 - our own script, in the experiment's container
            [DOCKER, "exec", "-i", NAME, "python3", "-c", CLIENT.read_text()],
            input=json.dumps(plan), capture_output=True, text=True, timeout=600, check=False,
        )  # fmt: skip
    finally:
        over.set()
        guard.join()
    lines = [json.loads(line) for line in ran.stdout.splitlines() if line.startswith("{")]
    if ran.returncode or hottest[0] >= STOP_AT:
        print(
            f"session ended early (code {ran.returncode}, {hottest[0]:.0f} C): {ran.stderr[-400:]}"
        )
    return [line for line in lines if "id" in line], hottest[0]


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def heard_to_the_end(engine: SpeechEngine, answer: dict[str, Any], name: str) -> bool:
    """Were the last words of the written answer really spoken? Judged by our own recognizer."""
    made = io.BytesIO()
    with wave.open(made, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(22050)
        out.writeframes(base64.b64decode(answer["audio"]))
    (OUT / f"{name}.wav").write_bytes(made.getvalue())
    checked, _ = check_wav(made.getvalue())
    spoken = words(engine.transcribe(checked, lambda: False).text)
    answer["spoken"] = " ".join(spoken)
    last = words(answer["text"])[-5:]
    return sum(w in spoken[-10:] for w in last) >= 3


def run(part: str, engine: SpeechEngine) -> dict[str, Any]:
    tools = [{"name": n, "description": about, "parameters": {"type": "object", "required": [arg],
              "properties": {arg: {"type": "string"}}}} for n, (about, arg, _) in TOOLS.items()]  # fmt: skip
    answers: list[dict[str, Any]] = []
    hottest = 0.0

    def session(sentences: list[str], how: str, **more: Any) -> None:
        nonlocal hottest
        over = {"interrupt": sound(OVER)} if more.pop("interrupt", False) else {}
        plan = {"instructions": how, **more,
                "turns": [{"id": s, "pcm": sound(s), **over} for s in sentences]}  # fmt: skip
        got, top = talk(plan)
        answers.extend(got)
        hottest = max(hottest, top)

    result: dict[str, Any] = {"part": part}
    if part == "turns":
        for n in range(0, 20, 5):
            session(TURNS[n : n + 5], CHAT)
        waits = sorted(a["first_sound"] for a in answers if a["first_sound"] is not None)
        result |= {"answered": len(waits), "median": statistics.median(waits) if waits else None,
                   "slowest": waits[-2:]}  # fmt: skip
        result["passed"] = len(waits) == 20 and result["median"] <= 1.5 and waits[18] <= 2.5
    elif part == "interrupt":
        for n in range(0, 10, 2):
            session(LONG[n : n + 2], DETAIL, interrupt=True)
        quiet = [a["quiet_after"] for a in answers if "quiet_after" in a]
        right = sum(
            bool({"four", "4"} & set(words(a.get("after", {}).get("text", "")))) for a in answers
        )
        result |= {"interrupted": len(quiet), "quiet_after": quiet, "new_question_answered": right}
        result["passed"] = len(quiet) == 10 and max(quiet) <= 0.5
    elif part == "tools":
        want = {s: name for name, (_, _, lines) in TOOLS.items() for s in lines}
        mixed = [lines[n] for n in range(4) for _, _, lines in TOOLS.values()]
        for n in range(0, 20, 4):
            session(mixed[n : n + 4], USE, tools=tools, tool_answers=ANSWERS)
        calls = {a["id"]: [c["name"] for c in a["calls"]] for a in answers}
        result["right"] = sum(calls.get(s, [])[:1] == [name] for s, name in want.items())
        result["invented"] = sum(c not in TOOLS for made in calls.values() for c in made)
        result["wrong"] = {s: made for s, made in calls.items() if made[:1] != [want[s]]}
        result["passed"] = result["right"] >= 18 and not result["invented"]
    elif part == "long":
        for n in range(0, 10, 2):
            session(LONG[n : n + 2], DETAIL)
        cut = [
            a["id"] for n, a in enumerate(answers) if not heard_to_the_end(engine, a, f"long-{n}")
        ]
        result |= {"answered": len(answers), "cut_short": cut}
        result["passed"] = len(answers) == 10 and len(cut) <= 1
    elif part == "minute":  # back to back, no cooling between: about a minute and a half of talk
        session([LONG[1], LONG[4], TURNS[1], TURNS[5]], DETAIL)
        waits = [a["first_sound"] for a in answers]
        result |= {"first_sounds": waits, "passed": len(waits) == 4 and hottest < STOP_AT
                   and None not in waits and waits[-1] <= waits[0] + 0.5}  # fmt: skip
    else:
        raise SystemExit(__doc__)
    for a in answers:
        a.pop("audio", None)
    result |= {"hottest": hottest, "errors": [e for a in answers for e in a["errors"]],
               "client_late": max((a["late"] for a in answers), default=None)}  # fmt: skip
    (OUT / f"{part}.json").write_text(json.dumps({"result": result, "answers": answers}, indent=1))
    return result


if __name__ == "__main__":
    if sys.argv[1:] == ["prepare"]:
        prepare()
    elif sys.argv[1:2] == ["run"] and sys.argv[2:]:
        speech = SpeechEngine()
        for chosen in sys.argv[2:]:
            print(json.dumps(run(chosen, speech)), flush=True)
    else:
        raise SystemExit(__doc__)
