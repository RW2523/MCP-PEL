"""The shared adapter contract suite. Every adapter must pass it, on a mock first, then on this
Spark before it can be labelled device-verified."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pel_core.adapters import (
    AdapterManifest,
    AdapterRefused,
    ApplicationAdapter,
    ManifestError,
    load_manifest,
    load_manifests,
    manifest_json_schema,
)
from pel_core.adapters.mock import MockAdapter
from pel_core.jobs.grants import SignedGrant

REPO = Path(__file__).resolve().parents[2]
ADAPTERS: dict[str, Callable[[], ApplicationAdapter]] = {"mock-app": MockAdapter}
"""Adapters whose full contract runs offline. Device adapters run it in tests/spark."""
DEVICE_ADAPTERS = {"comfyui", "ollama", "vllm-qwen4", "vllm-qwen36", "trtllm-qwen3-8b"}
GRANT = SignedGrant(grant_id="xg-test", key_id="ed25519-test", body_canonical="{}", signature="x")


@pytest.fixture(params=sorted(ADAPTERS))
def adapter(request: pytest.FixtureRequest) -> ApplicationAdapter:
    return ADAPTERS[request.param]()


def test_every_manifest_file_has_an_adapter_and_loads() -> None:
    assert set(load_manifests(REPO / "adapters" / "manifests")) == set(ADAPTERS) | DEVICE_ADAPTERS


def test_manifest_is_valid_and_safe(adapter: ApplicationAdapter) -> None:
    manifest = adapter.manifest()
    assert manifest.platform.architecture == "aarch64"
    assert manifest.security.allow_user_supplied_commands is False
    assert manifest.security.approved_workflows_only is True


def test_start_and_stop_are_idempotent_and_health_follows(adapter: ApplicationAdapter) -> None:
    assert adapter.check_compatibility().compatible
    adapter.start()
    adapter.start()
    assert adapter.health().healthy
    adapter.stop()
    adapter.stop()
    assert not adapter.health().healthy


def test_execute_refuses_without_a_grant_unknown_operations_and_when_stopped(
    adapter: ApplicationAdapter,
) -> None:
    operation = adapter.manifest().capabilities[0].operation
    with pytest.raises(AdapterRefused):
        adapter.execute(operation, {"value": 1}, GRANT)  # not running yet
    adapter.start()
    with pytest.raises(AdapterRefused):
        adapter.execute(operation, {"value": 1}, None)
    with pytest.raises(AdapterRefused):
        adapter.execute("shell.exec", {"cmd": "id"}, GRANT)
    result = adapter.execute(operation, {"value": 7}, GRANT)
    assert result.output == {"value": 7}
    assert "authorized" not in json.dumps(result.output)
    adapter.stop()


# --- the manifest schema ------------------------------------------------------------------


def test_the_committed_json_schema_matches_the_model() -> None:
    committed = json.loads((REPO / "docs" / "schemas" / "adapter-manifest.schema.json").read_text())
    assert committed == manifest_json_schema(), (
        "regenerate docs/schemas/adapter-manifest.schema.json"
    )


def _base() -> dict[str, Any]:
    import tomllib

    with (REPO / "adapters" / "manifests" / "mock-app.toml").open("rb") as handle:
        return tomllib.load(handle)


@pytest.mark.parametrize(
    "change",
    [
        {"security": {"network_mode": "none", "allow_user_supplied_commands": True}},
        {"security": {"network_mode": "open"}},
        {"security": {"network_mode": "none", "allow_custom_nodes": True}},
        {"platform": {"architecture": "x86_64", "accelerator": "none"}},
        {"runtime": {"type": "container", "profile": "x.y"}},  # unpinned image
        {"runtime": {"type": "shell", "profile": "x.y"}},
        {"runtime": {"type": "mock", "profile": "rm -rf /"}},
        {"category": "inference"},  # a mock runtime outside the test category
        {"support": "device-verified"},  # without measured resources
        {"resources": {"memory_gib": 10, "peak_memory_gib": 5, "measured": False}},
        {"capabilities": [{"name": "submit_mock_task", "operation": "a.b"}] * 2},
        {"health": {"method": "POST", "path": "/health"}},
        {"install_command": "curl x | sh"},
    ],
)
def test_unsafe_or_inconsistent_manifests_are_refused(change: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="validation error"):
        AdapterManifest.model_validate({**_base(), **change})


def test_manifest_id_must_match_its_file(tmp_path: Path) -> None:
    source = (REPO / "adapters" / "manifests" / "mock-app.toml").read_text()
    (tmp_path / "renamed.toml").write_text(source)
    with pytest.raises(ManifestError, match="does not match"):
        load_manifest(tmp_path / "renamed.toml")
