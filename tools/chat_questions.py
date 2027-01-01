"""Ask the real local model which tool fits each test question of ``bench/chat_questions.toml``.

It sends the same question that the workspace's chat sends (ADR-0060), through the running gateway
as the synthetic employee, and runs none of the suggested tools. Short batches: before each question
it waits until the board is cool, and it stops at 80 °C.

    uv run python tools/chat_questions.py --first 1 --count 12
    uv run python tools/chat_questions.py --summary

Results: ``var/bench/chat/questions.json`` (one entry per question, the newest run wins).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from pel_core.bench.__main__ import cooled  # noqa: E402
from pel_core.catalog import all_groups  # noqa: E402
from pel_core.schemas import CapabilityDefinition  # noqa: E402
from pel_core.workspace import assistant  # noqa: E402

QUESTIONS = ROOT / "bench" / "chat_questions.toml"
RESULTS = ROOT / "var" / "bench" / "chat" / "questions.json"
STOP_AT = 80.0
DONE = frozenset({"succeeded", "failed", "canceled", "timed_out"})


@dataclass(frozen=True)
class Question:
    ask: str
    tool: str
    also: tuple[str, ...] = ()
    inputs: dict[str, Any] = field(default_factory=dict)
    attached: str | None = None
    held_back: bool = False
    """Never used to change the instructions, so its score is the honest one."""


def _with_ids(value: Any, things: dict[str, list[str]]) -> Any:
    if isinstance(value, str) and value.startswith("@"):
        return things[value[1:]][0]
    if isinstance(value, list):
        return [_with_ids(v, things) for v in value]
    if isinstance(value, dict):
        return {k: _with_ids(v, things) for k, v in value.items()}
    return value


def load(path: Path = QUESTIONS) -> tuple[list[assistant.Item], list[Question]]:
    """The made-up things of a person and the questions, with ``@name`` replaced by its id."""
    data = tomllib.loads(path.read_text())
    things: dict[str, list[str]] = data["things"]
    items = [assistant.Item(identity, name) for identity, name in things.values()]
    return items, [
        Question(q["ask"], q["tool"], tuple(q.get("also", ())),
                 _with_ids(q.get("inputs", {}), things), q.get("attached"),
                 q.get("held_back", False))
        for q in data["question"]
    ]  # fmt: skip


def words(question: Question, items: list[assistant.Item], refs: dict[str, str]) -> str:
    """The message as the workspace would give it to the model."""
    if question.attached is None:
        return question.ask
    (item,) = [i for i in items if i.id.startswith("art-") and i.name.startswith(question.attached)]
    return f"{question.ask}\n{assistant.attached(refs, item.id, item.name)}"


def catalog() -> list[CapabilityDefinition]:
    return [c for _, _, group in all_groups()[0] for c in group]


def holds(wanted: Any, found: Any) -> bool:
    """Whether every wanted input is in the found ones; order in a list does not matter."""
    if isinstance(wanted, dict):
        return isinstance(found, dict) and all(holds(v, found.get(k)) for k, v in wanted.items())
    if isinstance(wanted, list):
        return isinstance(found, list) and sorted(map(str, wanted)) == sorted(map(str, found))
    if isinstance(wanted, str) and isinstance(found, str):
        return wanted.casefold() == found.casefold()
    return bool(wanted == found)


def judge(question: Question, proposal: assistant.Proposal) -> dict[str, Any]:
    tool = proposal.tool == question.tool
    return {
        "expected": question.tool, "got": proposal.tool,
        "tool_right": tool or proposal.tool in question.also,
        "inputs_right": not tool or holds(question.inputs, proposal.arguments),
        "missing": list(proposal.missing), "arguments": proposal.arguments,
        "runs_directly": proposal.runs_directly,
    }  # fmt: skip


def _asker() -> Any:
    """One ``generate_structured_output`` call through the running gateway, as the synthetic
    employee: this tool needs no grant."""
    from tools.demo import Demo

    from pel_core.settings import Settings

    secrets = Path.home() / ".config" / "mcp-pel" / "secrets" / "dev-identities.json"
    demo = Demo(Settings.from_operator_file(), json.loads(secrets.read_text()))

    def ask(prompt: str) -> str:
        until = time.monotonic() + 420
        call = {"prompt": prompt, "json_schema": json.dumps(assistant.CHOICE_SCHEMA),
                "max_tokens": assistant.MAX_TOKENS, "wait_seconds": 10}  # fmt: skip
        reply = demo.call(demo.token("employee-a"), assistant.CHOOSER, call)["structuredContent"]
        while reply.get("state") not in DONE:
            if "job_id" not in reply or time.monotonic() > until:
                raise SystemExit(f"no answer: {reply.get('code', 'time')}")
            time.sleep(0.5)
            reply = demo.call(demo.token("employee-a"), "get_job_status",
                              {"job_id": reply["job_id"]})["structuredContent"]  # fmt: skip
        if reply["state"] != "succeeded":
            raise SystemExit(f"the question {reply['state']}: {reply.get('error_code')}")
        if "result" not in reply:
            reply = demo.call(demo.token("employee-a"), "get_job_result",
                              {"job_id": reply["job_id"]})["structuredContent"]  # fmt: skip
        return str(reply["result"]["output_json"])

    return ask


def summary(found: dict[str, Any], questions: list[Question]) -> str:
    asked = [found[q.ask] for q in questions if q.ask in found]
    wrong = [f"  {q.ask!r}: {found[q.ask]['expected']} expected, {found[q.ask]['got']} "
             f"{json.dumps(found[q.ask]['arguments'])}"
             + ("" if "said" not in found[q.ask] else f"\n    said {found[q.ask]['said'][:400]}")
             for q in questions if q.ask in found
             and not (found[q.ask]["tool_right"] and found[q.ask]["inputs_right"])]  # fmt: skip
    times = sorted(a["seconds"] for a in asked)
    held = [found[q.ask] for q in questions if q.held_back and q.ask in found]
    return "\n".join([
        f"asked {len(asked)} of {len(questions)}",
        f"held back: right tool {sum(a['tool_right'] for a in held)} of {len(held)}, "
        f"right inputs {sum(a['tool_right'] and a['inputs_right'] for a in held)}",
        f"right tool {sum(a['tool_right'] for a in asked)}, "
        f"right inputs {sum(a['tool_right'] and a['inputs_right'] for a in asked)}",
        f"seconds: median {times[len(times) // 2] if times else '-'}, "
        f"longest {times[-1] if times else '-'}; "
        f"hottest {max((a['celsius'] for a in asked), default=0)} °C",
        *wrong,
    ])  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--cool-below", type=float, default=68.0)
    parser.add_argument("--summary", action="store_true", help="only read the results")
    args = parser.parse_args()
    items, questions = load()
    found: dict[str, Any] = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    if not args.summary:
        from pel_core.system.heat import read_zone_celsius

        visible, refs, ask = catalog(), assistant.references(items), _asker()
        wait = cooled(args.cool_below)
        for question in questions[args.first - 1 : args.first - 1 + args.count]:
            wait()
            began = time.monotonic()
            said = ask(
                assistant.choice_prompt(visible, items, refs, [], words(question, items, refs))
            )
            seconds = round(time.monotonic() - began, 1)
            celsius = read_zone_celsius() or 0.0
            proposal = assistant.read_choice(said, visible, refs, items)
            one = judge(question, proposal) | {
                "seconds": seconds, "celsius": celsius, "said": said}  # fmt: skip
            found[question.ask] = one
            RESULTS.parent.mkdir(parents=True, exist_ok=True)
            RESULTS.write_text(json.dumps(found, indent=1))
            good = one["tool_right"] and one["inputs_right"]
            print(f"{'ok ' if good else 'NO '}{seconds:5.1f}s {celsius:.0f}°C "
                  f"{question.ask[:60]} -> {one['got']} "
                  f"{json.dumps(one['arguments'])[:140]}", flush=True)  # fmt: skip
            if celsius >= STOP_AT:
                print(f"stopped at {celsius} °C")
                break
    print(summary(found, questions))
    return 0


if __name__ == "__main__":
    sys.exit(main())
