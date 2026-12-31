"""The coder's test output as a person sees it (ADR-0057): bounded, redacted, by label."""

from __future__ import annotations

import pytest

from pel_core.coding.testreport import MAX_OUTPUT, redact, report


def run(output: str, outcome: str = "failed") -> tuple[str, dict[str, object]]:
    return "c4", {"outcome": outcome, "tests_run": 3, "failures": 1, "errors": 0, "output": output}


@pytest.mark.parametrize(
    ("text", "gone"),
    [
        ("Authorization: Bearer abcdefgh12345678", "abcdefgh12345678"),
        ("password = hunter2222", "hunter2222"),
        ('{"api_key": "q1w2e3r4t5"}', "q1w2e3r4t5"),  # pragma: allowlist secret
        ("https://bob:pa55word@example.org/x", "pa55word"),  # pragma: allowlist secret
        ("ghp_abcdefghijklmnopqrstuvwxyz0123", "ghp_"),  # pragma: allowlist secret
        ("eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.abc", "eyJ"),
        ("-----BEGIN PRIVATE KEY-----\nMIIE\nxyz", "MIIE"),  # pragma: allowlist secret
        ("mail anna.berg@example.org now", "anna.berg"),
        ('File "/home/somebody/work/a.py", line 3', "somebody"),
        ("digest 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", "9f86d081"),
        ("\x1b[31mred\x1b[0m \u202etxt", "\x1b"),
    ],
)
def test_credentials_addresses_and_paths_do_not_leave(text: str, gone: str) -> None:
    assert gone not in redact(text)[0]


def test_ordinary_test_output_is_kept() -> None:
    text = (
        "FAIL: test_total (test_cart.CartTest.test_total)\n"
        "AssertionError: 12 != 13\n\nRan 3 tests in 0.002s\n\nFAILED (failures=1)"
    )
    assert redact(text) == (text, 0)


def test_the_output_is_the_redacted_end() -> None:
    secret = "ghp_" + "a1" * 20  # pragma: allowlist secret
    entry = report([run(secret + "x" * (MAX_OUTPUT - 10))], True)["shown"][0]
    assert len(entry["output"]) <= MAX_OUTPUT
    # cutting first would leave the end of the token, which no pattern knows any more
    assert "a1a1" not in entry["output"]
    assert entry["removed"] == 1


def test_a_label_that_may_not_leave_shows_counts_only() -> None:
    shown = report([run("private")], False)["shown"][0]
    assert shown["output"] is None
    assert (shown["tests_run"], shown["failures"]) == (3, 1)


def test_only_the_last_five_runs_are_shown_and_all_are_counted() -> None:
    runs = [run(str(n)) for n in range(7)]
    told = report(runs, True)
    assert told["runs"] == 7
    assert [t["output"] for t in told["shown"]] == ["2", "3", "4", "5", "6"]
