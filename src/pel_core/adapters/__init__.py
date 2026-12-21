"""Adapter SDK (P3.5): contracts, manifests, lifecycle with leases, and the mock adapter."""

from pel_core.adapters.base import AdapterCanceled, AdapterRefused, ApplicationAdapter
from pel_core.adapters.contracts import (
    AdapterManifest,
    CompatibilityReport,
    HealthStatus,
    RunResult,
    SupportLabel,
    manifest_json_schema,
)
from pel_core.adapters.lifecycle import (
    AppState,
    IllegalAppTransition,
    Lease,
    LifecycleManager,
    NotReady,
    check_app_transition,
)
from pel_core.adapters.manifests import ManifestError, load_manifest, load_manifests

__all__ = [
    "AdapterCanceled",
    "AdapterManifest",
    "AdapterRefused",
    "AppState",
    "ApplicationAdapter",
    "CompatibilityReport",
    "HealthStatus",
    "IllegalAppTransition",
    "Lease",
    "LifecycleManager",
    "ManifestError",
    "NotReady",
    "RunResult",
    "SupportLabel",
    "check_app_transition",
    "load_manifest",
    "load_manifests",
    "manifest_json_schema",
]
