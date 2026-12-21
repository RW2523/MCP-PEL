"""systemd user scopes for sandboxed processes: a memory and process cap for a whole process
tree (audit D3). Stdlib only, so the confined processes that import it start fast."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SYSTEMD_RUN = "/usr/bin/systemd-run"
ENV = "/usr/bin/env"


def session_environment() -> dict[str, str]:
    """Only what systemd-run needs to reach this user's systemd manager."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return {
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": os.environ.get(
            "DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus"
        ),
    }


def user_scopes_available() -> bool:
    """True when a systemd user scope with a pids limit can be created here."""
    if not (Path(SYSTEMD_RUN).is_file() and Path(ENV).is_file()):
        return False
    try:
        probe = subprocess.run(  # noqa: S603 - fixed argv
            [SYSTEMD_RUN, "--user", "--scope", "--quiet", "-p", "TasksMax=4", "--", "/bin/true"],
            env={"PATH": "/usr/bin:/bin", **session_environment()},
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0
