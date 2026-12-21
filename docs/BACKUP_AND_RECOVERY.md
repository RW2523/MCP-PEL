# Backup and recovery

What is backed up, how a backup is proven usable, and what has and has not been drilled.

## What a backup holds

`tools/backup.py backup` writes one file, mode 600, to `~/.local/share/mcp-pel/backups/`:

- a PostgreSQL dump of `mcp_pel` (custom format, taken inside MCP-PEL's own container): registry,
  policies, jobs, approvals, ledger, receipts, the hash-chained audit log, app state, synthetic
  finance data;
- the private artifact folder;
- a manifest with every SHA-256, the schema version and the receipt key id.

The whole file is sealed with AES-256-GCM. The key is `~/.config/mcp-pel/secrets/backup_key`
(created on first use, mode 600). **A backup is only as safe as that key, and the key sits beside
the other secrets on the Spark: keep a copy somewhere else.**

Not in a backup: Keycloak's own database is in the same PostgreSQL instance but a different
database, so it is not included; re-create sign-in with `tools/keycloak_setup.py`. Model weights,
images and the OpenShell install are reproducible from their lock files and are not included.
Neither are the secrets folder and the keys: back those up separately and securely.

## Proving a backup is usable (done on this Spark)

```bash
make release-check            # includes: a new backup, then the drill on it
uv run python tools/backup.py drill <file>   # drill an existing backup
```

The drill decrypts, checks every SHA-256, restores into a scratch database
(`mcp_pel_restore_drill`), and then verifies the schema version, row counts, the audit chain, every
receipt signed by the current key, and every artifact's digest. It drops the scratch database
afterwards and never touches the live one. A tampered backup is refused
(`tests/services/test_p9_gaps.py`). Last result: **PASSED** on 2026-12-21 (see `docs/STATUS.md`).

## Restoring for real (procedure; not yet drilled against the live database)

1. Stop the gateway and the console.
2. Keep the current state: `uv run python tools/backup.py backup`.
3. Restore the dump into a fresh database with the same name, as `pel_migrator`, from the
   decrypted backup (the drill's code shows each step), then `uv run alembic upgrade head`.
4. Put the artifact folder back, owner-only (700 folders, 600 files).
5. Run `uv run pelctl verify-audit` and the drill on the restored state.
6. Start the gateway; check `make test-services` against it before letting anyone in.

Step 3 has been exercised only against the scratch database. Treat a live restore as an
operation that needs its own review the first time.

## Failure drills

`tests/services/test_p9_drills.py` (device, opt-in) restarts MCP-PEL's own PostgreSQL, OpenShell
gateway and Keycloak while the gateway runs: requests fail closed with 503 while a service is
down and recover after it returns. Crash recovery of jobs and applications is in
`docs/BENCHMARKS.md` (measured) and the lifecycle tests.
