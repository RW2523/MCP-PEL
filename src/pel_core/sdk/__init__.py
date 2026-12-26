"""The application adapter SDK (D1, ADR-0040): everything a new adapter needs, in one place.

- the contract: ``ApplicationAdapter`` (compatibility, start, health, stop, execute), the
  manifest (``AdapterManifest`` with its data, settings and secret declarations) and results;
- helpers: ``require_grant``, ``parse``, ``check_cancel``, ``loopback_client``, ``bounded_json``;
- certification: ``certify_manifest`` (static, every manifest) and ``certify_adapter``
  (lifecycle, refusals, cancellation).

Start a new one with ``uv run python tools/new_adapter.py <id>``; see ``docs/ADAPTER_SDK.md``.
An adapter is still a reviewed module in this repository: nothing is loaded at run time.
"""

from pel_core.adapters.base import AdapterCanceled, AdapterRefused, ApplicationAdapter
from pel_core.adapters.contracts import (
    MAX_APPLICATION_LABEL,
    AdapterManifest,
    CompatibilityReport,
    DataHandling,
    HealthStatus,
    RunResult,
    SecretRef,
    SettingRef,
    SupportLabel,
)
from pel_core.adapters.manifests import ManifestError, load_manifest, load_manifests
from pel_core.sdk.certify import Finding, Report, certify_adapter, certify_manifest
from pel_core.sdk.kit import (
    bounded_json,
    check_cancel,
    loopback_client,
    loopback_url,
    parse,
    require_grant,
)

__all__ = [
    "MAX_APPLICATION_LABEL",
    "AdapterCanceled",
    "AdapterManifest",
    "AdapterRefused",
    "ApplicationAdapter",
    "CompatibilityReport",
    "DataHandling",
    "Finding",
    "HealthStatus",
    "ManifestError",
    "Report",
    "RunResult",
    "SecretRef",
    "SettingRef",
    "SupportLabel",
    "bounded_json",
    "certify_adapter",
    "certify_manifest",
    "check_cancel",
    "load_manifest",
    "load_manifests",
    "loopback_client",
    "loopback_url",
    "parse",
    "require_grant",
]
