"""The preflight is read-only and prints no addresses."""

from __future__ import annotations

import re

import pytest

from pel_core import preflight
from pel_core.preflight import Listener, classify_listener, parse_meminfo, summarize_listeners


def test_parse_meminfo_converts_kilobytes_and_skips_junk() -> None:
    text = "MemTotal:       127600528 kB\nMemAvailable:   121668404 kB\nHugePages_Total: 0\nbad\n"
    values = parse_meminfo(text)
    assert values["MemTotal"] == 127600528 * 1024
    assert values["MemAvailable"] == 121668404 * 1024
    assert values["HugePages_Total"] == 0
    assert "bad" not in values


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("0.0.0.0:22", Listener(22, "all_interfaces")),
        ("*:3389", Listener(3389, "all_interfaces")),
        ("[::]:22", Listener(22, "all_interfaces")),
        ("127.0.0.1:631", Listener(631, "loopback")),
        ("127.0.0.53%lo:53", Listener(53, "loopback")),
        ("[::1]:631", Listener(631, "loopback")),
        ("192.0.2.10%eth0:8443", Listener(8443, "specific_interface")),
        ("[2001:db8::1]%eth0:9000", Listener(9000, "specific_interface")),
        ("garbage", None),
        ("0.0.0.0:http", None),
    ],
)
def test_classify_listener(address: str, expected: Listener | None) -> None:
    assert classify_listener(address) == expected


def test_summarize_listeners_deduplicates_and_drops_addresses() -> None:
    ss_output = (
        "LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*\n"
        "LISTEN 0 4096 [::]:22 [::]:*\n"
        "LISTEN 0 128 127.0.0.1:631 0.0.0.0:*\n"
        "short line\n"
    )
    assert summarize_listeners(ss_output) == [
        Listener(22, "all_interfaces"),
        Listener(631, "loopback"),
    ]


def test_only_allowlisted_commands_can_run() -> None:
    with pytest.raises(ValueError, match="allowlist"):
        preflight._run(("docker", "run", "--rm", "busybox"))
    with pytest.raises(ValueError, match="allowlist"):
        preflight._run(("sh", "-c", "true"))


def test_allowlist_contains_no_mutating_verbs() -> None:
    mutating = {
        "run", "start", "stop", "restart", "rm", "rmi", "kill", "pull", "push", "exec",
        "install", "up", "down", "create", "build", "load", "prune", "sudo", "sh", "bash",
    }  # fmt: skip
    for argv in preflight.READ_ONLY_COMMANDS:
        assert mutating.isdisjoint(argv), argv


def test_report_contains_no_ip_addresses() -> None:
    report = "\n".join(preflight.build_report())
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", report)
    assert "read-only" in report
