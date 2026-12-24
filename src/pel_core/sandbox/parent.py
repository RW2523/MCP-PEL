"""A confined step dies with the gateway that started it (remediation R5).

Imported by the confined modules before anything else, so it depends on the standard library
only (no database, no network).
"""

from __future__ import annotations

import ctypes
import os
import signal

PR_SET_PDEATHSIG = 1


def die_with_parent(parent: int | None) -> bool:
    """Ask the kernel to kill this process when the gateway thread that started it ends, and say
    whether the gateway is still there. ``parent`` is the gateway's pid as the runner passed it;
    None (not asked, a direct test run) changes nothing."""
    if parent is None:
        return True
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) != 0:
            return False
    except (OSError, AttributeError):
        return False  # cannot arrange it: do not run detached from the gateway
    return os.getppid() == parent
