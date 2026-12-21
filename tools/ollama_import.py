"""Copy owner-approved Ollama models into MCP-PEL's own model store (P4, decision D6 option A).

Reads the existing store (``~/.ollama/models``) without changing it, copies each approved model's
manifest and the blobs it references into ``~/.local/share/mcp-pel/ollama/models`` (owner-only),
verifies every blob's SHA-256 against its content address, and writes the digests to
``deploy/model-profiles/ollama-models.lock.json`` as the provenance record. Downloads nothing.

Usage: uv run python tools/ollama_import.py nomic-embed-text:latest qwen4:35b-a3b
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

SOURCE = Path.home() / ".ollama" / "models"
TARGET = Path.home() / ".local" / "share" / "mcp-pel" / "ollama" / "models"
LOCK = Path(__file__).resolve().parents[1] / "deploy" / "model-profiles" / "ollama-models.lock.json"
REGISTRY = "registry.ollama.ai/library"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(16 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_blob(digest: str) -> int:
    name = digest.replace(":", "-")
    source, target = SOURCE / "blobs" / name, TARGET / "blobs" / name
    expected = digest.split(":", 1)[1]
    if target.exists() and _sha256(target) == expected:
        return target.stat().st_size
    if _sha256(source) != expected:
        raise SystemExit(f"refusing: source blob {name[:19]} does not match its digest")
    temp = target.with_suffix(".partial")
    shutil.copyfile(source, temp)
    os.chmod(temp, 0o600)
    if _sha256(temp) != expected:
        temp.unlink()
        raise SystemExit(f"refusing: copied blob {name[:19]} does not match its digest")
    temp.replace(target)
    return target.stat().st_size


def _existing_lock() -> dict[str, object]:
    """The lock as it stands, so importing one model keeps the others' records (audit D10)."""
    lock: dict[str, object] = {"source": "local copy of the owner's Ollama store", "models": {}}
    if LOCK.is_file():
        current = json.loads(LOCK.read_text())
        if isinstance(current, dict) and isinstance(current.get("models"), dict):
            lock["models"] = dict(current["models"])
    return lock


def main(models: list[str]) -> int:
    if not models:
        print(__doc__, file=sys.stderr)
        return 2
    for folder in (TARGET, TARGET / "blobs", TARGET / "manifests" / REGISTRY):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    TARGET.parent.chmod(0o700)
    lock = _existing_lock()
    for model in models:
        name, _, tag = model.partition(":")
        tag = tag or "latest"
        if not name.replace("-", "").replace(".", "").isalnum() or "/" in tag or ".." in model:
            raise SystemExit(f"refusing: unexpected model name {model!r}")
        manifest_path = SOURCE / "manifests" / REGISTRY / name / tag
        manifest = json.loads(manifest_path.read_text())
        layers = [manifest["config"], *manifest["layers"]]
        size = sum(_copy_blob(layer["digest"]) for layer in layers)
        target_manifest = TARGET / "manifests" / REGISTRY / name / tag
        target_manifest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        target_manifest.write_text(manifest_path.read_text())
        target_manifest.chmod(0o600)
        manifest_digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        lock["models"][f"{name}:{tag}"] = {  # type: ignore[index]
            "manifest_sha256": manifest_digest,
            "layers": {layer["mediaType"].rsplit(".", 1)[-1]: layer["digest"] for layer in layers},
            "bytes": size,
        }
        print(f"imported {name}:{tag}: {len(layers)} files, {size / 1e9:.2f} GB, digests verified")
    LOCK.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n")
    print(f"lock file: {LOCK}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
