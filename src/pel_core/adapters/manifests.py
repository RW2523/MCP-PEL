"""Loading reviewed adapter manifests from ``adapters/manifests/*.toml``. Any error refuses."""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import ValidationError

from pel_core.adapters.contracts import AdapterManifest


class ManifestError(ValueError):
    pass


def load_manifest(path: Path) -> AdapterManifest:
    try:
        with path.open("rb") as handle:
            manifest = AdapterManifest.model_validate(tomllib.load(handle))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise ManifestError(f"invalid manifest {path.name}: {type(error).__name__}") from None
    if manifest.id != path.stem:
        raise ManifestError(f"manifest id does not match file name: {path.name}")
    return manifest


def load_manifests(directory: Path) -> dict[str, AdapterManifest]:
    manifests = {}
    for path in sorted(directory.glob("*.toml")):
        manifest = load_manifest(path)
        manifests[manifest.id] = manifest
    return manifests
