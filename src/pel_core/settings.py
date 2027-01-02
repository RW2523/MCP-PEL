"""Validated process settings.

The one rule this module exists to enforce: test-only shortcuts can never be
active in real mode. The default mode is ``real``, so a missing or mistyped
variable removes shortcuts instead of enabling them.
"""

from __future__ import annotations

import os
from enum import StrEnum
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import AnyHttpUrl, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from pel_core.schemas import Identifier
from pel_core.secrets import check_owner_only

OPERATOR_FILE = Path.home() / ".config" / "mcp-pel" / "pel.env"


class PelMode(StrEnum):
    """How the process is allowed to behave."""

    TEST = "test"
    """Synthetic data, mock adapters and the test identity may be used."""

    REAL = "real"
    """Only real identity, policy and adapters. Mock-only code refuses to load."""


class MockOnlyFeatureError(RuntimeError):
    """A test-only feature was requested while running in real mode."""


class Settings(BaseSettings):
    """Process settings, read from ``PEL_*`` environment variables.

    Secrets are not settings. Keys and tokens arrive through secret mounts in
    later phases and never through this class.
    """

    model_config = SettingsConfigDict(
        env_prefix="PEL_",
        extra="forbid",
        frozen=True,
        case_sensitive=False,
    )

    mode: PelMode = PelMode.REAL
    """Fail closed: unset means real mode."""

    enable_test_identity: bool = False
    """Map a development credential to a server-held test identity. Test mode only."""

    enable_mock_adapters: bool = False
    """Register in-memory mock adapters. Test mode only."""

    enable_mock_jobs: bool = False
    """Register the test job tool ``submit_mock_task`` (it touches no data; service tests and
    drills use it). Off: a production gateway offers no test-only tool."""

    job_limit_per_user: Annotated[int, Field(ge=1, le=100)] = 8
    """Unfinished jobs one person may have at once; more are refused (P6.2)."""

    job_limit_per_tenant: Annotated[int, Field(ge=1, le=1000)] = 32

    job_payload_retention_hours: Annotated[int, Field(ge=1, le=720)] = 24
    """Finished jobs' requests (such as prompts) and results are erased after this long."""

    enable_image_generation: bool = False
    """Real mode, with local inference: generate_image through MCP-PEL's ComfyUI (P5.4)."""

    enable_viewer: bool = False
    """Real mode: the managed viewer under /viewer (P8), where a person sees the raw content of
    their own artifacts in a browser. Needs the pel-viewer client secret from the Keycloak setup."""

    enable_workspace: bool = False
    enable_app_api: bool = False
    """The private application API at /api (ADR-0045); loopback only until the owner says."""
    """Real mode: the private AI workspace under /workspace (W1, ADR-0035), a browser app for
    people on the gateway's one authorization path. Needs the pel-workspace client secret from
    the Keycloak setup."""

    video_allow_720p: bool = False
    """W3 video (ADR-0038): 720p clips. Off until this Spark has run them without freezing (two
    freezes during Wan generation on 2026-12-24); 480p is always offered."""

    execution_cache: bool = True
    """D1 (ADR-0041): an identical request by the same person under the same grant, roles,
    purpose, policy, models and data reuses a recent result (per capability, ``reuse_seconds``
    in the pool file). Every reused result still leaves only through ``get_job_result``."""

    heat_guard: bool = True
    """GPU jobs wait while the Spark is hot and stop before it overheats (three freezes from
    overheating, 2026-12-24/25). On by default; thresholds below, hottest of GPU and board."""
    heat_hold_c: float = Field(default=80.0, ge=50, le=100)
    """No new GPU job starts at this temperature or above..."""
    heat_cool_c: float = Field(default=75.0, ge=40, le=95)
    """...until every reading is below this one."""
    heat_stop_c: float = Field(default=90.0, ge=60, le=105)
    """Running GPU jobs stop at this temperature and fail as ``overheated``."""
    heat_pause_c: float = Field(default=70.0, ge=50, le=100)
    """While a video is made, its program is held still from this temperature until 10 °C less
    (ADR-0053). Must be below ``heat_stop_c``."""

    workspace_retention_days: int = Field(default=180, ge=1, le=3650)
    """Workspace conversations untouched for this many days are deleted (W2, ADR-0036)."""

    enable_live_vision: bool = False
    """Real mode, with local inference and the viewer: live vision sessions (E4, ADR-0024). The
    person's browser posts camera frames to the managed viewer; frames stay in memory only."""

    enable_speech: bool = False
    """Real mode: transcribe_audio, generate_audio and, with the workspace, voice sessions (A1,
    ADR-0050). Local models on the processor in confined steps; needs the reviewed speech files."""

    enable_agents: bool = False
    """Real mode, with the planner: run_agent, reviewed agent profiles whose calculations run in
    MCP-PEL's OpenShell sandbox (P7). Needs the OpenShell gateway user service running."""

    planner_extended: bool = False
    """``ask`` may also plan graph questions, document summaries and comparisons, video, audio,
    agents and workflows (ADR-0058). Off: its instructions have not run on the real model yet
    (PEL-Bench). Every step is authorized like a direct call either way."""

    enable_documents: bool = False
    """Real mode, with local inference: document search over Qdrant (P5.3). Needs the stack's
    Qdrant service and MCP-PEL's Ollama for embeddings."""

    qdrant_port: Annotated[int, Field(ge=1024, le=65535)] = 6333

    enable_local_inference: bool = False
    """Real mode: register generate_text, served by MCP-PEL's own Ollama container (P4.2).
    Off by default; turning it on lets permitted callers start the model (about 55 GiB)."""

    keep_text_model_loaded: bool = False
    """Load Qwen4 on MCP-PEL's Ollama when the gateway starts and keep it loaded (ADR-0061, owner
    decision 2027-01-01): about 40 GiB stay in use. It makes room for the planner when needed."""

    stream_text_answers: bool = False
    """Show a plain written answer in the workspace's chat while the model writes it (ADR-0063,
    owner decision 2027-01-01). Answers from private data always wait for their release."""

    strict_local: bool = True
    """No external model or network fallback. This release has no fallback to turn on, so
    ``false`` is refused at start-up rather than silently ignored (stabilization R11). It is
    enforced where data could leave: every model, vector-store and sandbox client accepts only a
    loopback address (adapters, ``OpenAICompatibleBackend``, ``QdrantStore``, ``OpenShellConfig``),
    and the model containers have no outbound route and no outside DNS."""

    port: Annotated[int, Field(ge=1024, le=65535)] = 8765
    """Loopback port for the gateway. The bind address is not configurable in this phase."""

    console_port: Annotated[int, Field(ge=1024, le=65535)] = 8766

    monitoring_scrape_address: IPv4Address | None = None
    """Monitoring (final stabilization): also serve the console's ``/metrics`` (and nothing else)
    on this address, port 9466, for MCP-PEL's own Prometheus. It must be the host's address on the
    no-egress Docker network (``deploy/monitoring/monitoring.sh`` prints it); never 0.0.0.0, a
    public or a tailnet address. Unset: ``/metrics`` stays on 127.0.0.1 only."""
    """Loopback port for the operator console (P8), a separate process with admin authority only.
    The managed viewer is served by the gateway itself, under /viewer."""

    dev_token_file: Path = Path("var/dev-tokens.json")
    """Where the test-mode gateway writes its throwaway tokens. Test mode only."""

    # --- P2: services on this machine. Every address is loopback in this phase. ---

    db_host: Literal["127.0.0.1"] = "127.0.0.1"
    """PostgreSQL address. Only loopback is accepted until ADR-0003's bind is approved."""

    db_port: Annotated[int, Field(ge=1024, le=65535)] = 54329
    db_name: Identifier = "mcp_pel"

    secrets_dir: Path = Path.home() / ".config" / "mcp-pel" / "secrets"
    """Owner-only directory holding service passwords. Never inside the repository."""

    receipt_key_file: Path = Path.home() / ".config" / "mcp-pel" / "keys" / "receipt-ed25519.pem"
    """Owner-only Ed25519 private key that signs release receipts (decided 2026-12-20)."""

    artifact_dir: Path = Path.home() / ".local" / "share" / "mcp-pel" / "artifacts"
    """Owner-only directory for private artifacts (P3.4). Never inside the repository."""

    artifact_quota_mib_per_user: Annotated[int, Field(ge=16, le=1_048_576)] = 1024
    """Live artifact bytes one person may hold (E1.3, ADR-0020)."""

    artifact_quota_mib_total: Annotated[int, Field(ge=16, le=4_194_304)] = 20_480
    """Live artifact bytes the whole store may hold (E1.3, ADR-0020)."""

    policy_dir: Path = Path("policies")
    enable_automation: bool = False
    """Real mode: computer automation on the reviewed targets in ``automation_dir`` (ADR-0048).
    Only the simulated target exists; nothing here controls a real computer."""
    automation_dir: Path = Path("automation/targets")

    enable_private_apis: bool = False
    """Real mode: calls to the private applications registered in ``private_api_dir`` (ADR-0052)."""
    private_api_dir: Path = Path("private_apis")

    enable_bridge: bool = False
    """D1 (ADR-0043): expose the tools of the reviewed downstream MCP servers in ``bridge_dir``
    (each confined, no network, authorized and audited like any tool)."""
    bridge_dir: Path = Path("bridge/servers")
    """Directory of versioned policy files. Loaded and validated at start-up; any error refuses
    to start."""

    workflow_dir: Path = Path("workflows")
    """Reviewed workflow templates (P6.1)."""

    agent_dir: Path = Path("agents")
    """Reviewed agent profiles (P7)."""

    agent_sandbox: Literal["openshell", "confined"] = "openshell"
    """Backend for agents' sandboxed computation (E3, ADR-0022). If it is not healthy, a gateway
    with agents enabled refuses to start; it never falls back to another backend."""

    code_repositories: Path = Path.home() / ".config" / "mcp-pel" / "coding_repositories.toml"
    """Repositories the coder agent may copy (E3, ADR-0023): an owner-only file kept outside Git,
    because it holds machine paths. Missing: no repository. Malformed: the gateway refuses to
    start."""

    enable_egress: bool = False
    """E5b (ADR-0027): the egress gateway. Off, MCP-PEL reaches nothing beyond loopback; on, only
    the reviewed destinations, the owner's chat and the owner's calendar link."""

    egress_destinations: Path = (
        Path(__file__).resolve().parents[2] / "egress" / "destinations_v1.toml"
    )
    """Reviewed public destinations (news feeds, the Telegram Bot API)."""

    owner_egress: Path = Path.home() / ".config" / "mcp-pel" / "egress.toml"
    """Owner-only, outside Git: the owner's Telegram chat and calendar link, and whose they are."""

    telegram_token_file: Path = (
        Path.home() / ".config" / "mcp-pel" / "secrets" / "telegram_bot_token"
    )
    """Owner-only secret: the bot token. Never logged, never sent anywhere but Telegram."""

    isolate_adapter_steps: bool = True
    """Run every model, document and image step in its own confined process (ADR-0029): cgroup
    caps, Landlock files and one model port, seccomp. Off only for diagnosis in test mode: real
    mode refuses to start with it off (remediation R4)."""

    min_free_disk_mib: Annotated[int, Field(ge=0, le=1_048_576)] = 20_480
    """Admission (final stabilization): below this much free space on the data disk, new jobs and
    new artifacts are refused (``RESOURCE_QUEUED`` / ``QUOTA_EXCEEDED``) instead of filling it."""

    orchestrator: Literal["standalone", "k3s"] = "standalone"
    """Where MCP-PEL's applications run (E6, ADR-0028): Docker (standalone, the default) or the
    owner-installed, locked-down K3s. Same adapters, lifecycle, jobs and policies either way;
    only each application's reviewed profile differs. An application without a reviewed K3s
    profile keeps its Docker profile, and the operator views say where each one runs."""

    planner_optimizations: str = ""
    """Speed switches for the planner's vLLM server (ADR-0059), comma-separated names from the
    closed list in ``pel_core.adapters.vllm_switches``. Empty (the default): the validated
    configuration. Standalone mode only. Unmeasured switches are for benchmarks, not for use."""

    k3s_apps_kubeconfig: Path = Path.home() / ".config" / "mcp-pel" / "k3s" / "apps.kubeconfig"
    """The gateway's narrow K3s identity (namespace mcp-pel only), written by the owner's
    install. Never the cluster's admin credential."""

    k3s_observer_kubeconfig: Path = (
        Path.home() / ".config" / "mcp-pel" / "k3s" / "observer.kubeconfig"
    )
    """The console's read-only K3s identity (E6)."""

    pool_file: Path = Path(__file__).resolve().parents[2] / "pools" / "worker_pools_v1.toml"
    """Reviewed worker pools and job priorities (E2, ADR-0021). Any error refuses to start."""

    issuer_url: AnyHttpUrl = AnyHttpUrl("http://127.0.0.1:18080/realms/mcp-pel")
    """The one token issuer the gateway accepts (Keycloak realm), exactly as it appears in `iss`."""

    issuer_keys_url: AnyHttpUrl | None = None
    """Where to fetch the issuer's signing keys, if not from ``issuer_url`` itself. Loopback only:
    lets the gateway read Keycloak's keys directly while tokens carry the public issuer."""

    public_url: AnyHttpUrl | None = None
    """The gateway's address as MCP hosts reach it; unset means ``http://127.0.0.1:<port>``.
    Loopback (http) or the Spark's Tailscale name
    (https, certificate from Tailscale; ADR-0003). The bind address stays 127.0.0.1 either way."""

    @model_validator(mode="after")
    def _addresses_are_loopback_or_tailnet(self) -> Self:
        for name in ("public_url", "issuer_url"):
            url = getattr(self, name)
            if url is None:
                continue
            if url.host == "127.0.0.1":
                if url.scheme != "http":
                    raise ValueError(f"{name}: loopback addresses use http")
            elif not (url.scheme == "https" and str(url.host).endswith(".ts.net")):
                raise ValueError(f"{name}: must be loopback or an https Tailscale (.ts.net) name")
        public = self.public_url
        if public is not None:
            if public.host == "127.0.0.1" and public.port != self.port:
                raise ValueError("public_url on loopback must use the gateway port")
            if public.path not in (None, "", "/"):
                raise ValueError("public_url must not have a path")
        keys = self.issuer_keys_url
        if keys is not None and (keys.host != "127.0.0.1" or keys.scheme != "http"):
            raise ValueError("issuer_keys_url must be a loopback http address")
        return self

    @model_validator(mode="after")
    def _strict_local_only(self) -> Self:
        if not self.strict_local:
            raise ValueError(
                "refusing to start: PEL_STRICT_LOCAL=false is not supported; this release has no "
                "external model or network fallback"
            )
        return self

    @model_validator(mode="after")
    def _no_unknown_settings(self) -> Self:
        """A ``PEL_*`` variable this class does not define is a mistake, not a no-op.

        Silently ignoring ``PEL_HOST`` or a misspelt flag would let an operator
        believe a setting took effect when it did not.
        """
        known = {f"PEL_{name}".upper() for name in type(self).model_fields}
        unknown = sorted(
            key for key in os.environ if key.upper().startswith("PEL_") and key.upper() not in known
        )
        if unknown:
            raise ValueError("refusing to start: unknown settings: " + ", ".join(unknown))
        return self

    @model_validator(mode="after")
    def _planner_optimizations_are_reviewed(self) -> Self:
        from pel_core.adapters.vllm_switches import parse_switches  # late: a lighter import

        if parse_switches(self.planner_optimizations) and self.orchestrator != "standalone":
            raise ValueError("planner_optimizations work in standalone mode only")
        return self

    @model_validator(mode="after")
    def _scrape_address_is_a_private_bridge(self) -> Self:
        address = self.monitoring_scrape_address
        if address is not None and not (
            address.is_private and not address.is_loopback and not address.is_unspecified
            and address not in IPv4Network("100.64.0.0/10")
        ):  # fmt: skip
            raise ValueError("monitoring_scrape_address must be a private Docker bridge address")
        return self

    @model_validator(mode="after")
    def _no_test_shortcuts_in_real_mode(self) -> Self:
        if self.mode is PelMode.REAL:
            enabled = [
                name
                for name, value in (
                    ("PEL_ENABLE_TEST_IDENTITY", self.enable_test_identity),
                    ("PEL_ENABLE_MOCK_ADAPTERS", self.enable_mock_adapters),
                    # Steps without their kernel caps: diagnosis only (remediation R4).
                    ("PEL_ISOLATE_ADAPTER_STEPS=false", not self.isolate_adapter_steps),
                )
                if value
            ]
            if enabled:
                raise ValueError(
                    "refusing to start: test-only settings are enabled in real mode: "
                    + ", ".join(enabled)
                )
        return self

    @property
    def resource_url(self) -> str:
        """This gateway's canonical MCP resource URI: the audience every token must carry."""
        return str(self.effective_public_url).rstrip("/") + "/mcp"

    @property
    def api_resource_url(self) -> str:
        """The application API's resource URI (ADR-0045): the audience its tokens carry, which
        the MCP endpoint never accepts (and the API never accepts the MCP audience)."""
        return str(self.effective_public_url).rstrip("/") + "/api"

    @property
    def effective_public_url(self) -> AnyHttpUrl:
        return self.public_url or AnyHttpUrl(f"http://127.0.0.1:{self.port}")

    @property
    def public_host(self) -> str:
        """The Host header MCP hosts send, e.g. ``spark.example.ts.net`` or ``127.0.0.1:8765``."""
        url = self.effective_public_url
        default = 443 if url.scheme == "https" else 80
        return str(url.host) if url.port in (None, default) else f"{url.host}:{url.port}"

    @classmethod
    def from_operator_file(cls, path: Path | None = None) -> Settings:
        """Settings from the environment plus the owner-only operator file, if it exists.

        The file (``~/.config/mcp-pel/pel.env``) holds non-secret addresses such as the tailnet
        name; unknown keys in it are refused like unknown environment variables.
        """
        path = path or OPERATOR_FILE
        if not path.exists():
            return cls()
        check_owner_only(path)
        return cls(_env_file=path)


def require_test_mode(settings: Settings, feature: str) -> None:
    """Guard for the first line of any mock-only code path.

    Raises:
        MockOnlyFeatureError: if the process is not in test mode.
    """
    if settings.mode is not PelMode.TEST:
        raise MockOnlyFeatureError(f"{feature} is test-only and cannot load in real mode")
