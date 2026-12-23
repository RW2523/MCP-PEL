"""Create roles added after a database was first initialized (idempotent). Prints no password.

The init script (deploy/postgres/init/10-roles.sh) creates every role on a new data volume. An
existing volume never runs it again, so a role added later (``pel_console``, P8; ``pel_hr``, the
HR managed view) is created here,
inside the PostgreSQL container, as its superuser, with the password from the container's own
secret mount. Run ``make stack-up`` first (it mounts the new secret).
"""

from __future__ import annotations

import subprocess
import sys

CONTAINER = "mcp-pel-postgres"
SQL = """
SELECT format('CREATE ROLE pel_console LOGIN PASSWORD %L', :'console_pw')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pel_console') \\gexec
GRANT CONNECT ON DATABASE mcp_pel TO pel_console;
SELECT format('CREATE ROLE pel_hr LOGIN PASSWORD %L', :'hr_pw')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pel_hr') \\gexec
GRANT CONNECT ON DATABASE mcp_pel TO pel_hr;
"""
"""psql does not substitute variables inside dollar quotes, so the statement is generated and run
with \\gexec only when the role is missing."""
SCRIPT = (
    'export PGPASSWORD="$(tr -d "\\n" < /run/secrets/pg_superuser)"; '
    'psql -v ON_ERROR_STOP=1 -q -h 127.0.0.1 -U "$POSTGRES_USER" -d mcp_pel '
    '--set=console_pw="$(tr -d "\\n" < /run/secrets/pg_console)" '
    '--set=hr_pw="$(tr -d "\\n" < /run/secrets/pg_hr)"'
)


def main() -> int:
    done = subprocess.run(  # noqa: S603 - fixed argv; the SQL goes on standard input
        ["docker", "exec", "-i", CONTAINER, "sh", "-c", SCRIPT],  # noqa: S607
        input=SQL, text=True, capture_output=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        print("could not create the roles (is the stack up with the pg_console and pg_hr secrets?)")
        return 1
    print("roles present: pel_console, pel_hr")
    return 0


if __name__ == "__main__":
    sys.exit(main())
