"""Every MCP-PEL container on a no-egress network also has no outside DNS (P7 finding).

Masquerade off removes the outbound route, but Docker's resolver still forwarded outside names
through the host, so a lookup of ``<data>.attacker.example`` could carry data out. Each container
therefore gets a dead resolver (``--dns 127.0.0.1``): container names still resolve, outside names
do not. These checks read the reviewed profiles and the compose file; the device check (a lookup
and a direct-IP connect from inside ``mcp-pel-noegress``) is in tests/spark/test_ollama_device.py.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROFILES = tuple(sorted(p.name for p in (ROOT / "deploy/model-profiles").glob("*.sh")))
"""Every reviewed profile, so a new one is checked without being listed (F2 added two)."""


def _docker_runs(script: str) -> list[str]:
    """Each ``docker run`` command in a profile, with its continuation lines joined."""
    joined = re.sub(r"\\\n\s*", " ", script)
    return [line for line in joined.splitlines() if "docker run" in line]


def test_every_networked_container_start_has_a_dead_resolver() -> None:
    checked = 0
    for name in PROFILES:
        runs = _docker_runs((ROOT / "deploy/model-profiles" / name).read_text())
        assert runs, name
        for run in runs:
            assert '--network "$NETWORK"' in run, (name, run)
            assert "--dns 127.0.0.1" in run, (name, run)
            checked += 1
    # ollama start and migrate, comfyui, vllm-qwen4, vllm-qwen36 (R03); TensorRT-LLM and the
    # vLLM measurement reference (F2, ADR-0034); the tuned planner (ADR-0059);
    # the VoiceChat experiment (ADR-0062).
    assert checked == 9
    assert len(PROFILES) == 8


def _compose_services(text: str) -> dict[str, list[str]]:
    """Top-level compose services and their own lines (two-space keys under ``services:``)."""
    services: dict[str, list[str]] = {}
    current: str | None = None
    in_services = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            in_services = line.rstrip() == "services:"
            current = None
            continue
        if in_services and re.fullmatch(r"  [a-z][a-z0-9_-]*:", line.rstrip()):
            current = line.strip().rstrip(":")
            services[current] = []
        elif in_services and current:
            services[current].append(line.strip())
    return services


def test_every_compose_service_has_a_dead_resolver() -> None:
    text = (ROOT / "deploy/compose.yaml").read_text()
    services = _compose_services(text)
    assert set(services) == {"postgres", "keycloak", "qdrant"}
    for name, lines in services.items():
        assert "dns: [127.0.0.1]" in lines, name
        assert "networks: [backend]" in lines, name
    assert 'com.docker.network.bridge.enable_ip_masquerade: "false"' in text


def test_the_profile_check_sees_a_missing_resolver() -> None:
    """The parser must flag a start command without the flag, not pass vacuously."""
    script = 'docker run -d --rm \\\n  --network "$NETWORK" \\\n  -p "127.0.0.1:1:1" image\n'
    runs = _docker_runs(script)
    assert len(runs) == 1
    assert "--dns 127.0.0.1" not in runs[0]


def test_the_compose_check_sees_a_missing_resolver() -> None:
    text = (
        "services:\n  a:\n    networks: [backend]\n    dns: [127.0.0.1]\n"
        "  b:\n    networks: [backend]\n"
    )
    services = _compose_services(text)
    assert "dns: [127.0.0.1]" in services["a"]
    assert "dns: [127.0.0.1]" not in services["b"]
