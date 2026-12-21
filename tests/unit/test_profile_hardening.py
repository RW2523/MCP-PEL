"""Every reviewed model profile starts a locked-down container (stabilization R03).

The Qwen3.6 fallback profile used to run as root, with a writable root filesystem, no capability
drop and internet access. This reads every profile in ``deploy/model-profiles`` (so a new one is
covered automatically) and requires the same hardening for every ``docker run`` in it.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROFILE_DIR = ROOT / "deploy/model-profiles"
REQUIRED = (
    '--network "$NETWORK"',
    "--dns 127.0.0.1",
    '--user "$(id -u):$(id -g)"',
    "--read-only",
    "--cap-drop ALL",
    "--security-opt no-new-privileges:true",
)


def _docker_runs(script: str) -> list[str]:
    joined = re.sub(r"\\\n\s*", " ", script)
    return [line for line in joined.splitlines() if "docker run" in line]


def _profiles() -> list[Path]:
    found = sorted(PROFILE_DIR.glob("*.sh"))
    assert len(found) >= 4
    return found


def test_every_profile_container_is_locked_down() -> None:
    for profile in _profiles():
        script = profile.read_text()
        runs = _docker_runs(script)
        assert runs, profile.name
        assert "NETWORK=mcp-pel-noegress" in script, profile.name
        for run in runs:
            for flag in REQUIRED:
                assert flag in run, (profile.name, flag)
            assert re.search(r"--pids-limit \d+", run), profile.name
            assert re.search(r"--memory \d+g", run), profile.name
            assert "--privileged" not in run, profile.name
            assert "--ipc=host" not in run, profile.name
            assert "/root/" not in run, profile.name  # no root-owned writable cache
            for port in re.findall(r"-p \"([^\"]+)\"", run):
                assert port.startswith("127.0.0.1:"), (profile.name, port)


def test_vllm_profiles_refuse_unreviewed_model_files() -> None:
    for name in ("qwen4-35b-a3b-fp8", "qwen36-35b-a3b-fp8"):
        script = (PROFILE_DIR / f"{name}.sh").read_text()
        assert "sha256sum --check --quiet" in script, name
        assert (PROFILE_DIR / f"{name}.config.sha256").is_file(), name
        assert "HF_HUB_OFFLINE=1" in script, name
        assert '-v "$WEIGHTS:/models/$SERVED:ro"' in script, name
