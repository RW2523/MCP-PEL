"""Print a Chromium host-resolver rule for the browser tests, or nothing.

When the stack uses the Spark's Tailscale name (P2.8), the sign-in pages live at that name, which
the Spark itself does not resolve (it does not use Tailscale DNS). The browser tests map the name
to this machine's Tailscale address for their own browser only; nothing on the system changes.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pel_core.settings import Settings


def main() -> int:
    host = Settings.from_operator_file().public_host
    if not host or host.startswith("127.0.0.1"):
        return 0
    ran = subprocess.run(
        ["/usr/bin/tailscale", "ip", "-4"], capture_output=True, text=True, check=False, timeout=10
    )
    address = ran.stdout.strip().splitlines()[0] if ran.returncode == 0 and ran.stdout else ""
    if address:
        print(f"MAP {host.split(':')[0]} {address}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
