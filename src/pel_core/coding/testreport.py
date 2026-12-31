"""What a person sees of the coder's test runs (ADR-0057): counts, and the end of the output.

Test output is written by the repository's own code, so it can hold anything that code can read or
print. It is shown only to the person who started the job, only when the repository's label may
leave the Spark, only its last part, and with anything that looks like a credential, a personal
address or a path of this machine replaced. The replacements are patterns: they lower the risk of
an accident and are no guarantee, which is why the label decides and not the redaction.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

MAX_RUNS = 5
"""The last runs of a job that are reported."""
MAX_OUTPUT = 2_000
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*-----|\Z)", re.S)),
    ("token", re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*")),
    ("token", re.compile(
        r"\b(?:gh[pousr]_|github_pat_|glpat-|sk-|pk-|hf_|xox[abprs]-|nvapi-|AKIA|ASIA|AIza)"
        r"[\w-]{12,}")),
    ("secret", re.compile(r"(?<=://)[^\s/@:]+:[^\s/@]+(?=@)")),
    ("secret", re.compile(r"(?i)(?<=\bbearer )[\w.~+/=-]{8,}")),
    ("secret", re.compile(
        r"(?i)(?:(?<=password)|(?<=passwd)|(?<=secret)|(?<=token)|(?<=api_key)|(?<=apikey)"
        r"|(?<=api-key)|(?<=private_key)|(?<=credential))[\"']?\s*[:=]\s*[\"']?[^\s\"',;]{4,}")),
    ("address", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("path", re.compile(
        r"(?<![\w.])/(?:home|root|tmp|var|etc|run|mnt|media|srv|opt|proc|sys)/[^\s\"',:;)]*")),
    ("secret", re.compile(r"(?<![\w/+=-])(?=[\w/+=-]*\d)(?=[\w/+=-]*[A-Za-z])[\w/+=-]{32,}")),
)  # fmt: skip


def redact(text: str) -> tuple[str, int]:
    """The text without control characters and with suspicious parts replaced by ``[kind removed]``,
    and how many parts were replaced."""
    text = _CONTROL.sub("", _ANSI.sub("", text.replace("\r\n", "\n").replace("\r", "\n")))
    count = 0
    for kind, pattern in _RULES:
        mark = f" = [{kind} removed]" if "password" in pattern.pattern else f"[{kind} removed]"
        text, n = pattern.subn(mark, text)
        count += n
    return text, count


def report(runs: Sequence[tuple[str, Mapping[str, Any]]], releasable: bool) -> dict[str, Any]:
    """``runs``: the step id and ``testrun.summarize`` of every test run, oldest first. Redaction
    happens before the text is cut, so a cut never leaves half of a secret behind."""
    shown = []
    for step, summary in runs[-MAX_RUNS:]:
        entry: dict[str, Any] = {
            "step": step, "outcome": summary["outcome"], "tests_run": summary["tests_run"],
            "failures": summary["failures"], "errors": summary["errors"],
            "output": None, "cut": False, "removed": 0,
        }  # fmt: skip
        if releasable:
            whole = str(summary["output"])
            text, removed = redact(whole)
            entry.update(output=text[-MAX_OUTPUT:], removed=removed,
                         cut=len(text) > MAX_OUTPUT or len(whole) >= 4_000)  # fmt: skip
        shown.append(entry)
    return {"runs": len(runs), "shown": shown}
