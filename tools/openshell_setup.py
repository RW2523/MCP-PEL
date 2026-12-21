"""Set up and check MCP-PEL's OpenShell gateway (P7). Downloads nothing.

    uv run python tools/openshell_setup.py verify    # every check below; exit 1 on any failure
    uv run python tools/openshell_setup.py install   # after verifying the binaries: PKI, config,
                                                     # CLI credentials, user unit (not started)

The operator downloads the release tarballs named in deploy/openshell/openshell.lock.json, checks
them against the release's checksum files, unpacks the four binaries into
~/.local/share/mcp-pel/openshell/bin and the Docker driver into .../libexec, and pulls the three
images by digest (docs/references/APPLICATION_INTEGRATION_GUIDE.md, OpenShell record).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()
DATA = HOME / ".local/share/mcp-pel/openshell"
CONFIG = HOME / ".config/mcp-pel/openshell"
PKI = CONFIG / "pki"
CLI_MTLS = CONFIG / "cli/openshell/gateways/https___127.0.0.1_17670/mtls"
UNIT = "mcp-pel-openshell-gateway.service"
LOCK = json.loads((ROOT / "deploy/openshell/openshell.lock.json").read_text())
HEADER = (
    "# Template: tools/openshell_setup.py renders it to ~/.config/mcp-pel/openshell/gateway.toml."
)
RENDERED = (
    "# Generated from deploy/openshell/gateway.toml.in by tools/openshell_setup.py; "
    "do not edit by hand."
)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rendered_config() -> str:
    template = (ROOT / "deploy/openshell/gateway.toml.in").read_text()
    return template.replace(HEADER, RENDERED).replace("@HOME@", str(HOME))


def check_binaries() -> list[str]:
    problems = []
    for relative, digest in LOCK["binaries"].items():
        path = DATA / relative
        if not path.is_file():
            problems.append(f"missing {relative}")
        elif sha256(path) != digest:
            problems.append(f"{relative} differs from the lock file")
        elif path.stat().st_mode & 0o077:
            problems.append(f"{relative} is accessible to other users")
    return problems


def check_images() -> list[str]:
    problems = []
    for role, reference in LOCK["images"].items():
        found = subprocess.run(  # noqa: S603 - fixed argv
            ["docker", "image", "inspect", reference, "--format", "{{.Id}}"],  # noqa: S607
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        if found.returncode != 0:
            problems.append(f"image for {role} not present: {reference}")
    return problems


def check_files() -> list[str]:
    problems = []
    config = CONFIG / "gateway.toml"
    if not config.is_file() or config.read_text() != rendered_config():
        problems.append("gateway.toml differs from the template (run install)")
    for key in (
        PKI / "ca.key",
        PKI / "server/tls.key",
        PKI / "jwt/signing.pem",
        CLI_MTLS / "tls.key",
    ):
        if not key.is_file():
            problems.append(f"missing {key.relative_to(HOME)}")
        elif key.stat().st_mode & 0o077:
            problems.append(f"{key.relative_to(HOME)} is readable by others")
    unit = HOME / ".config/systemd/user" / UNIT
    if not unit.is_file() or unit.read_text() != (ROOT / "deploy/openshell" / UNIT).read_text():
        problems.append("the user unit differs from deploy/openshell (run install)")
    return problems


def check_gateway() -> list[str]:
    sys.path.insert(0, str(ROOT / "src"))
    from pel_core.agents.openshell import (
        OpenShellConfig,
        OpenShellSandbox,
        policy_digest,
    )

    config = OpenShellConfig.default(ROOT)
    problems = []
    if policy_digest(config.policy) != config.policy_sha256:
        problems.append("the sandbox policy differs from the reviewed hash")
    if not OpenShellSandbox(config).healthy():
        problems.append(
            "the gateway is not running, not on 0.1.12, or refuses MCP-PEL's certificate"
        )
    return problems


def install() -> int:
    problems = check_binaries()
    if problems:
        print("\n".join(problems))
        return 1
    if not (PKI / "ca.key").is_file():
        PKI.mkdir(parents=True, exist_ok=True)
        PKI.chmod(0o700)
        subprocess.run(  # noqa: S603 - fixed argv
            [str(DATA / "bin/openshell-gateway"), "generate-certs", "--output-dir", str(PKI),
             "--server-san", "127.0.0.1", "--server-san", "localhost"],
            check=True, capture_output=True,
        )  # fmt: skip
    config = CONFIG / "gateway.toml"
    config.write_text(rendered_config())
    config.chmod(0o600)
    CLI_MTLS.mkdir(parents=True, exist_ok=True)
    for directory in (CONFIG / "cli", *CLI_MTLS.parents):
        if CONFIG / "cli" in (directory, *directory.parents) and directory.is_dir():
            directory.chmod(0o700)
    for source, target in (("ca.crt", "ca.crt"), ("client/tls.crt", "tls.crt"),
                           ("client/tls.key", "tls.key")):  # fmt: skip
        shutil.copyfile(PKI / source, CLI_MTLS / target)
        (CLI_MTLS / target).chmod(0o600)
    (DATA / "state").mkdir(parents=True, exist_ok=True)
    (DATA / "state").chmod(0o700)
    units = HOME / ".config/systemd/user"
    units.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "deploy/openshell" / UNIT, units / UNIT)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)  # noqa: S607
    print(f"installed; start with: systemctl --user start {UNIT}")
    return 0


def verify() -> int:
    problems = check_binaries() + check_images() + check_files()
    if not problems:
        problems = check_gateway()
    print("\n".join(problems) if problems else f"OpenShell {LOCK['version']}: all checks passed")
    return 1 if problems else 0


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "install":
        sys.exit(install())
    if command == "verify":
        sys.exit(verify())
    print(__doc__)
    sys.exit(2)
