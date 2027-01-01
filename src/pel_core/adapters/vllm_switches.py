"""Optional speed settings for the planner's vLLM server, one switch each (ADR-0059).

The validated configuration is ``deploy/model-profiles/qwen4-35b-a3b-fp8.sh`` and has no switch.
Each switch here adds one reviewed change to it, through a second profile with the same hardening
(``tuned-qwen4-35b-a3b-fp8.sh``). The list is closed: a switch is a name, never an argument, and
only the operator chooses it (``PEL_PLANNER_OPTIMIZATIONS``). A caller can neither choose nor see
a way to choose one. None is on by default, and none is recommended before it has been measured.
"""

from __future__ import annotations

from collections.abc import Iterable

SWITCHES: dict[str, str] = {
    "moe_triton": "moe",
    "moe_marlin": "moe",
    "trunk_fp8_channel": "trunk",
    "trunk_fp8_block": "trunk",
    "kv_fp8": "kv",
    "engram_disk": "engram",
    "mtp": "draft",
    "dflash2": "draft",
}
"""Switch -> what it changes. Two switches that change the same thing exclude each other. The
order here is the order in a variant's name, and the same as in the profile."""

VALIDATED = "validated"


def parse_switches(text: str | Iterable[str]) -> tuple[str, ...]:
    """The switches named in ``text`` (comma-separated), in their fixed order. Anything unknown,
    repeated or contradictory is an error, never ignored."""
    names = text.split(",") if isinstance(text, str) else list(text)
    names = [name.strip() for name in names if name.strip()]
    unknown = sorted(set(names) - set(SWITCHES))
    if unknown:
        raise ValueError(f"unknown planner optimization: {', '.join(unknown)}")
    if len(set(names)) != len(names):
        raise ValueError("a planner optimization is named twice")
    chosen = tuple(name for name in SWITCHES if name in names)
    changed = [SWITCHES[name] for name in chosen]
    if len(set(changed)) != len(changed):
        raise ValueError(f"these planner optimizations exclude each other: {', '.join(chosen)}")
    return chosen


def variant(switches: tuple[str, ...]) -> str:
    """A name for the configuration: ``validated``, or its switches joined with dots."""
    return ".".join(switches) or VALIDATED


def model_root(served: str, switches: tuple[str, ...]) -> str:
    """Where the weights are mounted. A tuned server mounts them in a folder named after its
    variant, and vLLM reports that path, so the server itself says which configuration it runs."""
    return f"/models/{variant(switches)}/{served}" if switches else f"/models/{served}"
