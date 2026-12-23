"""Create the service passwords for the P2 stack, once, outside the repository.

Writes one random password per role into ~/.config/mcp-pel/secrets/ (directory 700, files 600)
and the Keycloak environment file Compose reads. Existing files are never overwritten, and no
password is printed.
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

SECRETS_DIR = Path.home() / ".config" / "mcp-pel" / "secrets"
DATA_DIR = Path.home() / ".local" / "share" / "mcp-pel" / "pgdata"
PASSWORDS = (
    "pg_superuser", "pg_migrator", "pg_app", "pg_query", "pg_keycloak", "keycloak_admin",
    "qdrant_api_key", "pg_console", "pg_hr",
)  # fmt: skip


def _write_private(path: Path, content: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)


def main() -> int:
    SECRETS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    SECRETS_DIR.chmod(0o700)
    created = []
    for name in PASSWORDS:
        path = SECRETS_DIR / name
        if not path.exists():
            _write_private(path, secrets.token_urlsafe(32))
            created.append(name)
    env_file = SECRETS_DIR / "keycloak.env"
    if not env_file.exists():
        db = (SECRETS_DIR / "pg_keycloak").read_text().strip()
        admin = (SECRETS_DIR / "keycloak_admin").read_text().strip()
        _write_private(
            env_file,
            f"KC_DB_PASSWORD={db}\n"
            "KC_BOOTSTRAP_ADMIN_USERNAME=pel-bootstrap-admin\n"  # pragma: allowlist secret
            f"KC_BOOTSTRAP_ADMIN_PASSWORD={admin}\n",
        )
        created.append("keycloak.env")
    qdrant_env = SECRETS_DIR / "qdrant.env"
    if not qdrant_env.exists():
        key = (SECRETS_DIR / "qdrant_api_key").read_text().strip()
        _write_private(qdrant_env, f"QDRANT__SERVICE__API_KEY={key}\n")
        created.append("qdrant.env")
    for path in SECRETS_DIR.iterdir():
        if path.stat().st_mode & 0o077:
            print(f"refusing: {path.name} is readable by others", file=sys.stderr)
            return 1
    DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    DATA_DIR.chmod(0o700)
    print(f"secrets directory: {SECRETS_DIR} (created: {', '.join(created) or 'nothing new'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
