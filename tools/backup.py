"""Encrypted backup of MCP-PEL's state, and a restore drill that proves it is usable (P9).

    uv run python tools/backup.py backup         # one .pelbak in ~/.local/share/mcp-pel/backups
    uv run python tools/backup.py drill <file>   # restore into a scratch database, then check
    uv run python tools/backup.py round-trip     # a new backup, then the drill on it (release)

A backup is one file (mode 600): the PostgreSQL dump of ``mcp_pel`` (custom format, taken inside
MCP-PEL's own container) and the private artifact folder, with a manifest of SHA-256s, the schema
version and the receipt key id, sealed with AES-256-GCM. The key is
``~/.config/mcp-pel/secrets/backup_key`` (created on first use, mode 600). **A backup is only as
safe as that key: keep a copy of the key somewhere other than the backups.** The finance schema
holds synthetic data only.

The drill never touches the live database. It decrypts and checks every SHA-256, restores into
``mcp_pel_restore_drill``, then verifies:
- the audit chain;
- every receipt signature;
- table row counts against the manifest;
- every artifact file against its recorded digest.
Then it drops the scratch database and reports.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pel_core.audit.chain import ChainRow, verify_chain  # noqa: E402
from pel_core.receipts import SignedReceipt, key_id_for, load_public_key, verify_receipt  # noqa: E402
from pel_core.settings import Settings  # noqa: E402

CONTAINER = "mcp-pel-postgres"
MAGIC = b"PELBAK1\n"
SCRATCH = "mcp_pel_restore_drill"
TABLES = ("tenants", "users", "clients", "grants", "jobs", "release_receipts", "disclosure_events",
          "audit_events", "artifacts", "approvals", "documents")  # fmt: skip
SU = 'export PGPASSWORD="$(tr -d "\\n" < /run/secrets/pg_superuser)"; '


def _docker(script: str, *, data: bytes | None = None) -> bytes:
    done = subprocess.run(  # noqa: S603 - fixed argv; scripts are built from constants here
        ["docker", "exec", "-i", CONTAINER, "sh", "-c", SU + script],  # noqa: S607
        input=data, capture_output=True, check=False,
    )  # fmt: skip
    if done.returncode != 0:
        raise SystemExit(f"database step failed: {done.stderr.decode(errors='replace')[-300:]}")
    return done.stdout


def _sql(database: str, query: str) -> str:
    script = f'psql -v ON_ERROR_STOP=1 -At -h 127.0.0.1 -U "$POSTGRES_USER" -d {database} -c "$Q"'
    return _docker(f"Q={_quote(query)}; " + script).decode().strip()


def _count(database: str, table: str) -> int:
    if table not in TABLES:
        raise ValueError(table)
    return int(_sql(database, f"SELECT count(*) FROM pel.{table}"))  # noqa: S608 - fixed names


def _quote(text: str) -> str:
    return "'" + text.replace("'", "'\"'\"'") + "'"


def _key(settings: Settings) -> bytes:
    path = settings.secrets_dir / "backup_key"
    if not path.exists():
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(AESGCM.generate_key(bit_length=256))
    if path.stat().st_mode & 0o077:
        raise SystemExit("backup_key is readable by others; refusing")
    key = path.read_bytes()
    if len(key) != 32:
        raise SystemExit("backup_key is not a 256-bit key")
    return key


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def backup(settings: Settings) -> Path:
    dump = _docker('pg_dump -h 127.0.0.1 -U "$POSTGRES_USER" -d mcp_pel -Fc')
    artifacts = io.BytesIO()
    with tarfile.open(fileobj=artifacts, mode="w:gz") as tar:
        if settings.artifact_dir.is_dir():
            tar.add(settings.artifact_dir, arcname="artifacts")
    counts = {t: _count("mcp_pel", t) for t in TABLES}
    files = {}
    if settings.artifact_dir.is_dir():
        files = {f.name: _sha(f.read_bytes()) for f in sorted(settings.artifact_dir.iterdir())
                 if f.is_file() and len(f.name) == 48}  # fmt: skip
    public = settings.receipt_key_file.with_suffix(".pub.pem")
    manifest = {
        "format": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "schema": _sql("mcp_pel", "SELECT version_num FROM pel.alembic_version"),
        "receipt_key_id": key_id_for(load_public_key(public)),
        "db_sha256": _sha(dump),
        "artifacts_sha256": _sha(artifacts.getvalue()),
        "row_counts": counts,
        "artifact_files": files,
    }
    bundle = io.BytesIO()
    with tarfile.open(fileobj=bundle, mode="w") as tar:
        parts = {"manifest.json": json.dumps(manifest, indent=2).encode(), "db.dump": dump,
                 "artifacts.tar.gz": artifacts.getvalue()}  # fmt: skip
        for name, data in parts.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    nonce = os.urandom(12)
    sealed = AESGCM(_key(settings)).encrypt(nonce, bundle.getvalue(), MAGIC)
    out_dir = Path.home() / ".local/share/mcp-pel/backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir.chmod(0o700)
    path = out_dir / f"mcp-pel-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.pelbak"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(MAGIC + nonce + sealed)
    print(
        f"backup written: {path} ({path.stat().st_size // 1024} KiB, schema {manifest['schema']})"
    )
    return path


def _open(settings: Settings, path: Path) -> tuple[dict[str, Any], bytes, bytes]:
    raw = path.read_bytes()
    if not raw.startswith(MAGIC):
        raise SystemExit("not an MCP-PEL backup")
    nonce, sealed = raw[len(MAGIC) : len(MAGIC) + 12], raw[len(MAGIC) + 12 :]
    try:
        bundle = AESGCM(_key(settings)).decrypt(nonce, sealed, MAGIC)
    except Exception:
        raise SystemExit("cannot decrypt: wrong key, or the file was altered") from None
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r") as tar:
        for member in tar.getmembers():
            if member.isfile() and member.name in {"manifest.json", "db.dump", "artifacts.tar.gz"}:
                handle = tar.extractfile(member)
                if handle is not None:
                    files[member.name] = handle.read()
    manifest = json.loads(files["manifest.json"])
    if _sha(files["db.dump"]) != manifest["db_sha256"]:
        raise SystemExit("database dump digest mismatch")
    if _sha(files["artifacts.tar.gz"]) != manifest["artifacts_sha256"]:
        raise SystemExit("artifact archive digest mismatch")
    return manifest, files["db.dump"], files["artifacts.tar.gz"]


def drill(settings: Settings, path: Path, public_keys: list[Path]) -> int:
    """Problems fail the drill (the restore differs from the backup, or a signature under a
    supplied key fails). Warnings describe the source as it was when backed up."""
    manifest, dump, artifacts = _open(settings, path)
    problems: list[str] = []
    warnings: list[str] = []
    _sql("postgres", f"DROP DATABASE IF EXISTS {SCRATCH}")
    _sql("postgres", f"CREATE DATABASE {SCRATCH}")
    try:
        _docker(f'pg_restore -h 127.0.0.1 -U "$POSTGRES_USER" -d {SCRATCH} --no-owner '
                "--no-privileges --exit-on-error", data=dump)  # fmt: skip
        schema = _sql(SCRATCH, "SELECT version_num FROM pel.alembic_version")
        if schema != manifest["schema"]:
            problems.append(f"schema {schema} != {manifest['schema']}")
        for table in TABLES:  # names from this file only, never from the backup itself
            expected = int(manifest["row_counts"].get(table, -1))
            found = _count(SCRATCH, table)
            if found != expected:
                problems.append(f"{table}: {found} rows, backup recorded {expected}")
        chain = json.loads(_sql(SCRATCH, "SELECT coalesce(json_agg(json_build_array(seq, "
                                "body_canonical, prev_hash, hash) ORDER BY seq), '[]') "
                                "FROM pel.audit_events"))  # fmt: skip
        check = verify_chain(ChainRow(*row) for row in chain)
        if not check.ok:
            problems.append(f"audit chain broken at seq {check.first_bad_seq}")
        keys = {}
        for key_path in public_keys:
            key = load_public_key(key_path)
            keys[key_id_for(key)] = key
        receipts = json.loads(_sql(SCRATCH, "SELECT coalesce(json_agg(json_build_array("
                                   "receipt_id, key_id, body_canonical, signature)), '[]') "
                                   "FROM pel.release_receipts"))  # fmt: skip
        known = [r for r in receipts if r[1] in keys]
        bad = [r[0] for r in known if not verify_receipt(SignedReceipt(*r), keys).ok]
        if bad:
            problems.append(f"{len(bad)} receipts under a supplied key fail to verify")
        foreign = len(receipts) - len(known)
        if foreign:
            others = len({r[1] for r in receipts} - set(keys))
            warnings.append(
                f"{foreign} receipts are signed by {others} keys not supplied; not verifiable here"
            )
        stored = json.loads(_sql(SCRATCH, "SELECT coalesce(json_object_agg(storage_name, sha256), "
                                 "'{}') FROM pel.artifacts WHERE deleted_at IS NULL"))  # fmt: skip
        expected = manifest.get("artifact_files", {})
        with tempfile.TemporaryDirectory() as scratch:
            with tarfile.open(fileobj=io.BytesIO(artifacts), mode="r:gz") as tar:
                tar.extractall(scratch, filter="data")
            restored = Path(scratch) / "artifacts"
            got = (
                {f.name: _sha(f.read_bytes()) for f in restored.iterdir()}
                if restored.is_dir()
                else {}
            )
        if got != expected:
            changed = sum(1 for k in expected if k in got and got[k] != expected[k])
            absent = len(set(expected) ^ set(got))
            problems.append(f"artifact files differ from the backup: {absent} missing or extra, "
                            f"{changed} changed")  # fmt: skip
        without = sum(1 for name in stored if name not in expected)
        mismatched = sum(
            1 for name, digest in stored.items() if name in expected and expected[name] != digest
        )
        if without or mismatched:
            warnings.append(
                f"in the source at backup time: {without} live artifact rows had no file, "
                f"{mismatched} files no longer matched their recorded digest"
            )
    finally:
        _sql("postgres", f"DROP DATABASE IF EXISTS {SCRATCH}")
    summary = (f"restore drill of {path.name}: schema {manifest['schema']}, "
               f"{len(chain)} audit events (chain {'intact' if check.ok else 'BROKEN'}), "
               f"{len(receipts)} receipts, {len(stored)} live artifacts")  # fmt: skip
    print(summary)
    for warning in warnings:
        print(f"warning: {warning}")
    print("PASSED" if not problems else "FAILED:\n- " + "\n- ".join(problems))
    return 0 if not problems else 1


def main() -> int:
    settings = Settings.from_operator_file()
    if len(sys.argv) >= 2 and sys.argv[1] == "backup":
        backup(settings)
        return 0
    if len(sys.argv) >= 2 and sys.argv[1] == "round-trip":
        made = backup(settings)
        return drill(settings, made, [settings.receipt_key_file.with_suffix(".pub.pem")])
    if len(sys.argv) >= 3 and sys.argv[1] == "drill":
        # The operator's receipt key, plus any retired public keys given after the file.
        keys = [settings.receipt_key_file.with_suffix(".pub.pem"), *map(Path, sys.argv[3:])]
        return drill(settings, Path(sys.argv[2]), keys)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
