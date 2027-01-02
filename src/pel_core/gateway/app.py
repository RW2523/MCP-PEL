"""The ASGI application and its two composition roots.

``build_dev_gateway``   test mode: test identity, synthetic SQLite store, memory ledger and audit,
                        a throwaway receipt key. Refuses real mode.
``build_real_gateway``  real mode: Keycloak tokens, the PostgreSQL registry, ledger, receipts and
                        audit, the owner-only receipt key. Every dependency is checked at start-up
                        and any failure refuses to start.

Both use the same policy files, the same Cedar engine, the same gateway service and the same
release steps, so the test path and the real path cannot drift apart in what they enforce.
"""

from __future__ import annotations

import functools
import logging
import os
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.lowlevel import Server
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from sqlalchemy import Engine, text
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from pel_core.access_requests import AccessRequests, requestable_purposes
from pel_core.adapters import ApplicationAdapter, LifecycleManager
from pel_core.adapters.comfyui import ComfyUIAdapter
from pel_core.adapters.keep import KeepLoaded
from pel_core.adapters.live import LiveTexts
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.state_store import PostgresAppStateStore
from pel_core.adapters.trtllm import APP as TRTLLM_APP
from pel_core.adapters.trtllm import TrtllmAdapter
from pel_core.adapters.vllm import VllmAdapter
from pel_core.adapters.vllm_switches import parse_switches
from pel_core.agents.openshell import OpenShellConfig, OpenShellSandbox
from pel_core.agents.profiles import (
    COMPUTE,
    RUN_TESTS,
    AgentProfile,
    ProfileError,
    load_profiles,
)
from pel_core.agents.runner import RUN_AGENT, AgentRunner, Coding
from pel_core.agents.runner import Sandbox as AgentSandbox
from pel_core.api.app import AppChat, ApplicationApi
from pel_core.approvals import ApprovalStore
from pel_core.artifacts import ArtifactStore
from pel_core.audit import AuditLog
from pel_core.audit.postgres import PostgresAuditLog
from pel_core.automation.session import EXECUTE_BROWSER_TASK, AutomationSessions, BrowserTask
from pel_core.automation.targets import AutomationTarget, TargetError, load_targets
from pel_core.bridge.config import load_servers
from pel_core.budgets import DiskGuard
from pel_core.clock import Clock, utc_now
from pel_core.coding.apply import APPLY_CODE_CHANGE, ApplyCodeChange
from pel_core.coding.changes import ChangeStore
from pel_core.coding.repositories import CodeRepository, RepositoryError, load_repositories
from pel_core.db.engine import make_engine
from pel_core.document_collections import CollectionStore
from pel_core.documents import DocumentRegistry
from pel_core.egress import DestinationError, EgressClient, load_destinations, load_owner_egress
from pel_core.egress.client import Fetch, Resolver
from pel_core.emergency import EmergencyState
from pel_core.forecast import Forecast
from pel_core.gateway.access_tools import AccessTools
from pel_core.gateway.agent_tools import AgentTools, CodeAccess
from pel_core.gateway.artifact_tools import ArtifactTools
from pel_core.gateway.automation_tools import AutomationTools
from pel_core.gateway.backend_tools import BackendTools
from pel_core.gateway.bridge_tools import BridgeTools
from pel_core.gateway.document_tools import DocumentTools
from pel_core.gateway.forecast_tools import ForecastTools
from pel_core.gateway.job_tools import JOB_POLICY_NAMES, MOCK_CAPABILITY, JobTools
from pel_core.gateway.mcp_server import build_mcp_server
from pel_core.gateway.preview_tools import PreviewTools
from pel_core.gateway.private_api_tools import PrivateApiTools
from pel_core.gateway.recorded_video_tools import RecordedVideoTools
from pel_core.gateway.schedule_tools import ScheduleTools
from pel_core.gateway.self_service_tools import PostgresSources, SelfServiceTools
from pel_core.gateway.service import GatewayService
from pel_core.gateway.speech_tools import SpeechTools
from pel_core.gateway.vision_tools import VisionTools
from pel_core.gateway.workflow_tools import WorkflowTools
from pel_core.guard import ReleaseGuard
from pel_core.hr import HrRecords
from pel_core.identity.dev import DevIdentityProvider
from pel_core.identity.jwks import IssuerKeys
from pel_core.identity.registry import RegistryIdentityResolver
from pel_core.identity.tokens import API_SCOPE, GATEWAY_SCOPE, JwtVerifier
from pel_core.identity.transport import RegistryTokenVerifier
from pel_core.incidents import SEVERE_EGRESS, Incidents
from pel_core.inference.backends import BACKENDS as INFERENCE_BACKENDS
from pel_core.inference.backends import TEXT_BACKENDS
from pel_core.jobs import (
    GrantIssuer,
    GrantVerifier,
    Job,
    PostgresJobStore,
    Worker,
    mock_long_task,
)
from pel_core.jobs.analysis import ANALYZE_DOCUMENT as ANALYZE_DOCUMENT_JOB
from pel_core.jobs.analysis import GENERATE_EMBEDDINGS as GENERATE_EMBEDDINGS_JOB
from pel_core.jobs.analysis import AnalyzeDocument, GenerateEmbeddings
from pel_core.jobs.ask import ASK, FALLBACK_APP, PLANNER_APP, Ask
from pel_core.jobs.backends import BENCHMARK_MODEL as BENCHMARK_JOB
from pel_core.jobs.backends import EVALUATE_MODEL as EVALUATE_JOB
from pel_core.jobs.backends import SuiteJob
from pel_core.jobs.cache import ExecutionCache, model_epoch
from pel_core.jobs.documents import (
    ANSWER_FROM_DOCUMENTS,
    INDEX_DOCUMENT,
    SEARCH_DOCUMENTS,
    AnswerFromDocuments,
    IndexDocument,
    SearchDocuments,
)
from pel_core.jobs.images import GENERATE_IMAGE, IMAGE_APP, GenerateImage
from pel_core.jobs.inference import GENERATE_TEXT, TEXT_APP, TEXT_MODEL, GenerateText
from pel_core.jobs.knowledge import (
    ANSWER_FROM_GRAPH,
    BUILD_KNOWLEDGE_GRAPH,
    AnswerFromGraph,
    BuildKnowledgeGraph,
)
from pel_core.jobs.pools import JOB_CAPABILITIES as POOLED_CAPABILITIES
from pel_core.jobs.pools import PoolError, load_pools
from pel_core.jobs.reading import (
    COMPARE_DOCUMENTS,
    SUMMARIZE_DOCUMENTS,
    CompareDocuments,
    SummarizeDocuments,
)
from pel_core.jobs.recorded_video import (
    ANALYZE_VIDEO,
    PROCESS_VIDEO,
    AnalyzeVideo,
    ProcessVideo,
)
from pel_core.jobs.speech import GENERATE_AUDIO, TRANSCRIBE_AUDIO, GenerateAudio, TranscribeAudio
from pel_core.jobs.store import JobLimits
from pel_core.jobs.structured import GENERATE_STRUCTURED, GenerateStructured
from pel_core.jobs.video import GENERATE_VIDEO, GENERATE_VIDEO_FROM_IMAGE, GenerateVideo
from pel_core.jobs.vision import ANALYZE_IMAGE, AnalyzeImage
from pel_core.jobs.worker import JOB_MEMORY_MIB
from pel_core.knowledge import GraphStore
from pel_core.ledger import MemoryReleaseCommitter, PostgresReleaseCommitter
from pel_core.meetings import MeetingTools
from pel_core.news import READ_NEWS_FEEDS, NewsTools
from pel_core.notifications import (
    SEND_NOTIFICATION,
    NotificationTools,
    SendNotification,
    TelegramNotifier,
)
from pel_core.orchestration import app_profile, placement
from pel_core.orchestration.kube import Kubectl
from pel_core.orchestration.workers import WorkerControl
from pel_core.planner.scope import EXTENDED, MEASURED
from pel_core.policy import CedarPolicyEngine, PolicySet, load_policy_set
from pel_core.presentations import PresentationTools
from pel_core.private_api.call import INVOKE_PRIVATE_API, InvokePrivateApi
from pel_core.private_api.config import PrivateApi, PrivateApiError, load_apis
from pel_core.receipts import ReceiptSigner
from pel_core.registry import CapabilityRegistry
from pel_core.registry.access import access_capabilities
from pel_core.registry.agents import agent_capabilities, apply_code_change_capability
from pel_core.registry.analysis import (
    ANALYSIS_CAPABILITIES,
    ANALYSIS_RESULT,
    EMBEDDING_CAPABILITIES,
    EMBEDDINGS_RESULT,
    GENERATE_EMBEDDINGS,
)
from pel_core.registry.artifacts import ARTIFACT_CAPABILITIES, LIST_ARTIFACTS
from pel_core.registry.automation import AUTOMATION_CAPABILITIES, BROWSER_TASK_RESULT
from pel_core.registry.backends import (
    BACKEND_CAPABILITIES,
    BENCHMARK_MODEL,
    COMPARE_INFERENCE_BACKENDS,
    EVALUATE_MODEL,
    LIST_INFERENCE_BACKENDS,
    SUITE_CAPABILITIES,
    SUITE_RESULT,
)
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.registry.collections import (
    COLLECTION_CAPABILITIES,
    LIST_COLLECTIONS,
    READING_RESULTS,
)
from pel_core.registry.documents import (
    ANSWER_RESULT,
    DOCUMENT_CAPABILITIES,
    INDEX_RESULT,
    LIST_DOCUMENTS,
    SEARCH_RESULT,
)
from pel_core.registry.egress_tools import (
    NOTIFY_RESULT,
    PROPOSE_MEETING_TIMES,
    SEND_AGENT_NOTIFICATION,
    news_capability,
)
from pel_core.registry.forecast import estimate_capability
from pel_core.registry.jobs import (
    IMAGE_GENERATION_CAPABILITIES,
    INFERENCE_CAPABILITIES,
    JOB_CAPABILITIES,
    PLANNER_CAPABILITIES,
    TEST_ONLY_CAPABILITIES,
    VISION_CAPABILITIES,
    ask_capability,
    ask_result_schema,
    job_result_capability,
)
from pel_core.registry.knowledge import (
    KNOWLEDGE_CAPABILITIES,
    KNOWLEDGE_RESULTS,
    QUERY_KNOWLEDGE_GRAPH,
)
from pel_core.registry.live_vision import LIVE_VISION_CAPABILITIES, VISION_SESSION_RESULT
from pel_core.registry.presentations import EXTRACT_PRESENTATION
from pel_core.registry.preview import PREVIEW_EXECUTION
from pel_core.registry.private_api import private_api_capabilities, private_api_result
from pel_core.registry.recorded_video import (
    VIDEO_ANALYSIS_CAPABILITIES,
    VIDEO_ANALYSIS_RESULT,
    VIDEO_PART_CAPABILITIES,
    VIDEO_PART_RESULT,
)
from pel_core.registry.schedules import schedule_capabilities
from pel_core.registry.self_service import SELF_SERVICE_CAPABILITIES
from pel_core.registry.speech import (
    AUDIO_CAPABILITIES,
    AUDIO_RESULT,
    TRANSCRIPT_RESULT,
    VOICE_CAPABILITIES,
    VOICE_SESSION_RESULT,
)
from pel_core.registry.video import VIDEO_CAPABILITIES, VIDEO_RESULT
from pel_core.registry.workflows import workflow_capabilities, workflow_result_schema
from pel_core.resources import DEFAULT_HEADROOM_MIB, ResourceLedger, meminfo_mib
from pel_core.retrieval import PassageIndex, Retriever
from pel_core.runtime.aggregate import SyntheticFinanceStore
from pel_core.runtime.postgres_finance import PostgresFinanceStore
from pel_core.sandbox.adapter_executor import APPS
from pel_core.sandbox.adapter_executor import APPS as STEP_APPS
from pel_core.sandbox.cleanup import GatewayPresence
from pel_core.sandbox.compute import ConfinedSandbox
from pel_core.sandbox.isolated_adapter import IsolatedAdapter
from pel_core.sandbox.runner import SandboxRunner
from pel_core.sandbox.scope import user_scopes_available
from pel_core.schedules import SCHEDULABLE, Scheduler, ScheduleStore
from pel_core.schemas import CapabilityDefinition, TrustedContext
from pel_core.schemas._base import contract_json, stable_json
from pel_core.secrets import SecretFileError, check_owner_only, read_secret
from pel_core.settings import PelMode, Settings, require_test_mode
from pel_core.speech.engine import Speech, SpeechEngine
from pel_core.speech.live import MAX_MINUTES as VOICE_MAX_MINUTES
from pel_core.speech.live import VOICE_SESSION, LiveVoice, VoiceSession
from pel_core.synthetic import generate
from pel_core.system import SystemProbe
from pel_core.system.commands import CommandRunner
from pel_core.system.heat import HeatGuard
from pel_core.vector import QdrantStore
from pel_core.video import Video, VideoReader
from pel_core.viewer.app import Viewer
from pel_core.viewer.server import build_viewer, tailnet_origin
from pel_core.vision.live import MAX_MINUTES as VISION_MAX_MINUTES
from pel_core.vision.live import VISION_SESSION, LiveFrames, VisionSession
from pel_core.web.failclosed import FailClosed
from pel_core.workflows import TemplateError, WorkflowTemplate, load_templates
from pel_core.workflows.engine import RUN_WORKFLOW, WorkflowEngine
from pel_core.workflows.steps import StepRunner
from pel_core.workspace.app import Workspace
from pel_core.workspace.conversations import PostgresConversations
from pel_core.workspace.manager import ConversationManager
from pel_core.workspace.preferences import PostgresPreferences
from pel_core.workspace.server import build_workspace

LOOPBACK_HOST = "127.0.0.1"
"""The gateway binds to loopback only until the tailnet bind is approved (ADR-0003)."""

MCP_PATH = "/mcp"
MAX_REQUEST_BODY_BYTES = 6 * 1024 * 1024
"""Large enough for one artifact upload (about 4.4 MiB); every capability bounds its own
arguments much lower (2 KiB by default)."""

_logger = logging.getLogger("pel.gateway")
SUITE_APPS = frozenset(b.application for b in INFERENCE_BACKENDS if b.id in TEXT_BACKENDS)
"""The applications the fixed suites may run on (F2, ADR-0034)."""
POOL_POLL_SECONDS = 0.5
COLD_START_SECONDS = 300
"""Margin a job deadline keeps above its own work limit for a model's cold start (R2)."""
"""Idle poll interval of pool workers (E2): more workers, so each polls less often."""
WORKER_PUBLISH_SECONDS = 5.0
"""How often worker states reach pel.worker_status for the console (E6)."""

_NO_ISSUER = AnyHttpUrl("http://issuer.invalid")
"""Test mode has no authorization server; the SDK still requires an issuer URL."""


class StartupError(RuntimeError):
    """A dependency of the real-mode gateway is missing or wrong. The gateway does not start."""


def transport_security(public_host: str | None = None) -> TransportSecuritySettings:
    """Host and Origin allowlist: loopback, plus the one public (Tailscale) name if configured."""
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    if public_host and not public_host.startswith("127.0.0.1"):
        hosts.append(public_host)
        origins.append(f"https://{public_host}")
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
    )


def build_asgi_app(
    server: Server[Any],
    verifier: TokenVerifier,
    auth: AuthSettings,
    public_host: str | None = None,
) -> Starlette:
    """Streamable HTTP, stateless, whole-response JSON, bearer token required.

    Stateless: every request is authenticated and authorized on its own.
    JSON responses: nothing is streamed, so no partial output precedes the release check.
    Host and Origin validation for loopback is switched on by the SDK for this host.
    """
    app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        json_response=True,
        host=LOOPBACK_HOST,
        max_request_body_size=MAX_REQUEST_BODY_BYTES,
        auth=auth,
        token_verifier=verifier,
        transport_security=transport_security(public_host),
    )
    app.add_middleware(FailClosed)  # outermost of the app's own: no unhandled error leaks detail
    return app


def health_routes(engine: Engine, keys: IssuerKeys) -> list[Route]:
    """``/healthz`` (the process answers) and ``/readyz`` (the database and the issuer's keys are
    usable), blueprint section 11. No authentication and no detail beyond one word: they are
    for a supervisor on the Spark, and Tailscale does not forward them (R32)."""

    def healthz(request: Request) -> Response:
        return JSONResponse({"status": "ok"}, headers={"cache-control": "no-store"})

    def readyz(request: Request) -> Response:
        try:
            with engine.connect() as db:
                db.execute(text("SELECT 1"))
            ready = keys.usable()
        except Exception:
            ready = False
        return JSONResponse(
            {"ready": ready}, status_code=200 if ready else 503,
            headers={"cache-control": "no-store"},
        )  # fmt: skip

    return [Route("/healthz", healthz), Route("/readyz", readyz)]


def process_worker_id(base: str) -> str:
    """A worker id unique to this gateway process (remediation R5). Leases are fenced by worker id
    and attempt: with fixed ids, a gateway still shutting down and its successor were the same
    worker, so the old process could renew, finish or lose a job the new one had claimed."""
    return f"{base}-{os.getpid()}-{secrets.token_hex(3)}"


@dataclass(frozen=True)
class DevGateway:
    app: Starlette
    identity: DevIdentityProvider
    service: GatewayService
    audit: AuditLog
    store: SyntheticFinanceStore
    committer: MemoryReleaseCommitter
    policies: PolicySet

    def close(self) -> None:
        self.store.close()


def build_dev_gateway(settings: Settings, clock: Clock = utc_now) -> DevGateway:
    """Wire the slice over synthetic data in memory. Refuses to run outside test mode."""
    require_test_mode(settings, "the test-mode gateway")
    policies = load_policy_set(settings.policy_dir)
    identity = DevIdentityProvider(settings, clock, policy_version=policies.version)
    audit = AuditLog()
    store = SyntheticFinanceStore(settings, generate())
    committer = MemoryReleaseCommitter(ReceiptSigner.ephemeral(), audit, clock)
    service = GatewayService(
        registry=CapabilityRegistry(BUILTIN_CAPABILITIES),
        policy=CedarPolicyEngine(policies, clock=clock),
        store=store,
        release_guard=ReleaseGuard(clock),
        committer=committer,
        audit=audit,
        clock=clock,
        policy_hash=policies.hash,
    )
    app = build_asgi_app(
        build_mcp_server(service, identity),
        identity,
        AuthSettings(issuer_url=_NO_ISSUER, resource_server_url=None),
    )
    return DevGateway(
        app=app,
        identity=identity,
        service=service,
        audit=audit,
        store=store,
        committer=committer,
        policies=policies,
    )


@dataclass(frozen=True)
class RealGateway:
    app: Starlette
    service: GatewayService
    app_engine: Engine
    query_engine: Engine
    policies: PolicySet
    signer: ReceiptSigner
    jobs: PostgresJobStore
    owners: RegistryIdentityResolver
    policy_engine: CedarPolicyEngine
    clock: Clock = utc_now
    work_dir: Path = field(default_factory=lambda: Path.home() / ".local/share/mcp-pel/work")
    """Owner-only parent of per-job sandbox work directories (P3.7)."""
    lifecycle: LifecycleManager | None = None
    """Applications behind adapter-backed capabilities (P4.2); None when inference is off."""
    app_state: PostgresAppStateStore | None = None
    artifacts: ArtifactStore | None = None
    documents: DocumentRegistry | None = None
    vectors: QdrantStore | None = None
    graphs: GraphStore | None = None
    """Knowledge graphs of indexed documents (W3, ADR-0037)."""
    workflows: Mapping[str, WorkflowTemplate] = field(default_factory=dict)
    agents: Mapping[str, AgentProfile] = field(default_factory=dict)
    sandbox: AgentSandbox | None = None
    repositories: Mapping[str, CodeRepository] = field(default_factory=dict)
    """Repositories the coder profile may copy (E3, ADR-0023)."""
    automation: Mapping[str, AutomationTarget] = field(default_factory=dict)
    automation_sessions: AutomationSessions | None = None
    """Computer automation (ADR-0048): reviewed targets and the running sessions' progress."""
    frames: LiveFrames | None = None
    """Live vision frame slots (E4, ADR-0024), shared by the viewer and the session jobs."""
    private_apis: dict[str, PrivateApi] = field(default_factory=dict)
    secrets_dir: Path | None = None
    video: Video | None = None
    """The reader of recorded videos (ADR-0051); None where ffmpeg is not installed."""
    speech: Speech | None = None
    voice: LiveVoice | None = None
    """Local speech and the voice sessions in memory (A1, ADR-0050)."""
    schedules: bool = False
    """Scheduled tasks are on (E5a, ADR-0025): housekeeping fires due runs."""
    forecast: Forecast | None = None
    """Resource-aware planning inputs (E7, ADR-0026)."""
    notifier: TelegramNotifier | None = None
    """E5b (ADR-0027): the owner's Telegram chat, through the egress gateway."""
    notify_owner: str | None = None
    viewer: Viewer | None = None
    """The managed viewer (P8), mounted at /viewer when ``PEL_ENABLE_VIEWER`` is on."""
    workspace: Workspace | None = None
    """The private workspace (W1, ADR-0035), at /workspace when ``PEL_ENABLE_WORKSPACE`` is on."""
    emergency: EmergencyState | None = None
    """The owner's emergency stop (F1, ADR-0033); the command runner sets it."""
    presence: GatewayPresence | None = None
    planner_extended: bool = False
    keep_model: bool = False
    live_texts: LiveTexts | None = None
    """Written answers as they are written (ADR-0063); None when that is off."""
    """Keep the main text model loaded (ADR-0061)."""
    heat: HeatGuard | None = None
    """GPU pools wait while the Spark is hot and stop before it overheats (``PEL_HEAT_GUARD``)."""
    housekeeping_seconds: float = 30.0
    job_retention: timedelta = timedelta(hours=24)
    worker_count: int = 2
    """Generic workers, used only when the job store has no pool file (tests, dev mode)."""
    _control: list[WorkerControl] = field(default_factory=list)
    incidents: Incidents | None = None
    """Severe violations: recorded, alerted in the console, the job quarantined."""
    grant_key: list[Ed25519PublicKey] = field(default_factory=list)
    """Shared with the confined adapter steps: the public key of this gateway's grants."""
    _worker_stop: threading.Event = field(default_factory=threading.Event)
    _worker_thread: list[threading.Thread] = field(default_factory=list)

    @property
    def worker_control(self) -> WorkerControl | None:
        """The operator's view of and say over the job workers (E6, ADR-0028), once started."""
        return self._control[0] if self._control else None

    def _notify(self, ctx: TrustedContext, text: str) -> int:
        """A workflow's notify step: only to the chat's owner, never for an agent (ADR-0027)."""
        if self.notifier is None or ctx.user_id != self.notify_owner or ctx.agent_id is not None:
            raise PermissionError("not the chat's owner")
        return self.notifier.send(text)

    def _granted_handlers(self) -> dict[str, Any]:
        handlers: dict[str, Any] = {}
        if self.notifier is not None and self.notify_owner is not None:
            handlers[SEND_NOTIFICATION] = SendNotification(
                self.owners, ApprovalStore(self.app_engine, self.clock), self.notifier,
                lambda ctx, capability, outcome: self.service.record_step(ctx, capability, outcome),
                self.notify_owner, self.service.permits,
            )  # fmt: skip
        if self.artifacts is not None:  # F1: confined readers; a scan also needs the model
            handlers[ANALYZE_DOCUMENT_JOB] = AnalyzeDocument(
                self.lifecycle, self.artifacts, self.owners
            )
        if self.private_apis and self.secrets_dir is not None:  # ADR-0052
            handlers[INVOKE_PRIVATE_API] = InvokePrivateApi(
                apis=self.private_apis, owners=self.owners,
                approvals=ApprovalStore(self.app_engine, self.clock),
                permits=self.service.permits, secrets_dir=self.secrets_dir,
            )  # fmt: skip
        if self.video is not None and self.artifacts is not None:  # ADR-0051
            handlers[PROCESS_VIDEO] = ProcessVideo(
                self.video, self.artifacts, self.owners, self.clock
            )
            handlers[ANALYZE_VIDEO] = AnalyzeVideo(
                self.lifecycle, self.video, self.artifacts, self.owners, self.speech
            )
        if self.speech is not None and self.artifacts is not None:  # A1 (ADR-0050)
            handlers[TRANSCRIBE_AUDIO] = TranscribeAudio(self.speech, self.artifacts, self.owners)
            handlers[GENERATE_AUDIO] = GenerateAudio(self.speech, self.artifacts, self.owners)
            if self.voice is not None:
                handlers[VOICE_SESSION] = VoiceSession(self.speech, self.owners, self.voice)
        if self.automation and self.automation_sessions and self.artifacts is not None:
            handlers[EXECUTE_BROWSER_TASK] = BrowserTask(
                targets=self.automation, owners=self.owners,
                approvals=ApprovalStore(self.app_engine, self.clock), artifacts=self.artifacts,
                permits=self.service.permits, sessions=self.automation_sessions,
                record=lambda ctx, capability, outcome: self.service.record_step(
                    ctx, capability, outcome
                ),
            )  # fmt: skip
        if self.lifecycle is None:
            return handlers
        if any(self.lifecycle.has(app) for app in SUITE_APPS):  # F2 (ADR-0034)
            handlers[BENCHMARK_JOB] = SuiteJob(self.lifecycle, "benchmark")
            handlers[EVALUATE_JOB] = SuiteJob(self.lifecycle, "evaluate")
        if self.lifecycle.has(TEXT_APP):
            handlers[GENERATE_TEXT] = GenerateText(self.lifecycle, texts=self.live_texts)
            handlers[GENERATE_STRUCTURED] = GenerateStructured(self.lifecycle)
            if self.frames is not None:
                handlers[VISION_SESSION] = VisionSession(self.lifecycle, self.owners, self.frames)
            if self.artifacts is not None:
                handlers[ANALYZE_IMAGE] = AnalyzeImage(self.lifecycle, self.artifacts, self.owners)
            handlers[GENERATE_EMBEDDINGS_JOB] = GenerateEmbeddings(self.lifecycle)
            if self.documents is not None and self.vectors is not None:
                parts = (
                    self.lifecycle, self.owners, self.documents, self.vectors,
                    Retriever(PassageIndex(self.app_engine), self.graphs),
                    CollectionStore(self.app_engine, self.clock),
                )  # fmt: skip
                if self.artifacts is not None:
                    handlers[INDEX_DOCUMENT] = IndexDocument(*parts, artifacts=self.artifacts)
                handlers[SEARCH_DOCUMENTS] = SearchDocuments(*parts)
                handlers[ANSWER_FROM_DOCUMENTS] = AnswerFromDocuments(*parts)
                handlers[SUMMARIZE_DOCUMENTS] = SummarizeDocuments(*parts)  # ADR-0056
                handlers[COMPARE_DOCUMENTS] = CompareDocuments(*parts)
                if self.graphs is not None:  # W3 (ADR-0037)
                    handlers[ANSWER_FROM_GRAPH] = AnswerFromGraph(*parts, graphs=self.graphs)
                    if self.artifacts is not None:
                        handlers[BUILD_KNOWLEDGE_GRAPH] = BuildKnowledgeGraph(
                            *parts, artifacts=self.artifacts, graphs=self.graphs
                        )
        if self.lifecycle.has(IMAGE_APP) and self.artifacts is not None:
            handlers[GENERATE_IMAGE] = GenerateImage(self.lifecycle, self.artifacts, self.owners)
            for video in (GENERATE_VIDEO, GENERATE_VIDEO_FROM_IMAGE):  # W3 (ADR-0038)
                handlers[video] = GenerateVideo(
                    self.lifecycle, self.artifacts, self.owners, video, heat=self.heat
                )
        if self.lifecycle.has(PLANNER_APP):
            scope = EXTENDED if self.planner_extended else MEASURED
            planner = Ask(self.service, self.owners, self.lifecycle, scope=scope)
            if self.documents is not None:
                planner.names = CollectionStore(self.app_engine, self.clock).named_in
            handlers[ASK] = planner
        return handlers

    def start_worker(self, worker_id: str = "gateway-worker-1", poll_seconds: float = 0.2) -> None:
        """Run ``worker_count`` job workers (distinct ids, so attempt fencing holds) and one
        housekeeping thread."""
        worker_id = process_worker_id(worker_id)
        issuer = GrantIssuer(
            owners=self.owners,
            policy=self.policy_engine,
            clock=self.clock,
            policy_names=JOB_POLICY_NAMES,
        )
        handlers = self._granted_handlers()
        self.grant_key[:] = [issuer.public_key]  # confined adapter steps verify grants with it
        verifier = GrantVerifier({issuer.key_id: issuer.public_key}, self.clock)
        if self.workflows:
            handlers[RUN_WORKFLOW] = WorkflowEngine(
                templates=self.workflows,
                service=self.service,
                owners=self.owners,
                issuer=issuer,
                verifier=verifier,
                handlers=handlers,
                resources=ResourceLedger(self.app_engine, self.clock),
                memory_mib=JOB_MEMORY_MIB,
                approvals=ApprovalStore(self.app_engine, self.clock),
                feasible=self.forecast.feasible_now if self.forecast is not None else None,
                notify=self._notify if self.notifier is not None else None,
                permits=self.service.permits,
            )
        coding = None
        if self.repositories and self.artifacts is not None:
            changes = ChangeStore(self.app_engine, self.clock)
            coding = Coding(
                repositories=self.repositories, policy=self.policy_engine, changes=changes,
                artifacts=self.artifacts,
            )  # fmt: skip
            handlers[APPLY_CODE_CHANGE] = ApplyCodeChange(
                owners=self.owners, policy=self.policy_engine, repositories=self.repositories,
                changes=changes, artifacts=self.artifacts,
                approvals=ApprovalStore(self.app_engine, self.clock), clock=self.clock,
                record=lambda ctx, capability, outcome: self.service.record_step(
                    ctx, capability, outcome
                ),
            )  # fmt: skip
        if isinstance(handlers.get(ASK), Ask):
            # The planner's document, text and image steps run inside the ask job, each under a
            # child grant for that step alone (final stabilization); never a composite job.
            planned = {
                k: v for k, v in handlers.items()
                if k in {"generate_text", "analyze_image", "search_documents",
                         "answer_from_documents", "answer_from_graph"}
            }  # fmt: skip
            handlers[ASK].steps = StepRunner(
                service=self.service, owners=self.owners, issuer=issuer, verifier=verifier,
                handlers=planned, resources=ResourceLedger(self.app_engine, self.clock),
                memory_mib=JOB_MEMORY_MIB,
            )  # fmt: skip
        if self.agents:
            # An agent can never reach a composite job (another agent, a workflow, the planner),
            # nor apply a change: that needs a person's approval (ADR-0023).
            leaf = {
                k: v for k, v in handlers.items()
                if k not in {RUN_WORKFLOW, RUN_AGENT, ASK, APPLY_CODE_CHANGE,
                             EXECUTE_BROWSER_TASK, INVOKE_PRIVATE_API}
            }  # fmt: skip
            handlers[RUN_AGENT] = AgentRunner(
                profiles=self.agents,
                steps=StepRunner(
                    service=self.service,
                    owners=self.owners,
                    issuer=issuer,
                    verifier=verifier,
                    handlers=leaf,
                    resources=ResourceLedger(self.app_engine, self.clock),
                    memory_mib=JOB_MEMORY_MIB,
                ),
                schemas={c.name: c.input_schema for c in self.service.all_capabilities()},
                sandbox=self.sandbox,
                lifecycle=self.lifecycle,
                coding=coding,
            )

        def worker(
            name: str, pool: str | None = None, min_free_mib: int = 0, guarded: bool = False
        ) -> Worker:
            heat = self.heat if guarded else None
            return Worker(
                self.jobs,
                name,
                {MOCK_CAPABILITY: mock_long_task},
                issuer=issuer,
                verifier=verifier,
                heartbeat_every=1.0,
                resources=ResourceLedger(self.app_engine, self.clock),
                sandbox=SandboxRunner(self.work_dir, memory_mib=1024, cpu_seconds=60),
                granted_handlers=handlers,
                pool=pool,
                can_claim=claim_rule(min_free_mib, heat),
                incidents=self.incidents,
                overheated=heat.must_stop if heat is not None else None,
                stopping=self._worker_stop,
                emergency=self.emergency.confirmed if self.emergency is not None else None,
            )

        # Each worker has a short, stable name the operator steers it by (E6): <pool>-<n>.
        control = WorkerControl(self.app_engine, self.clock, worker_id)
        self._control[:] = [control]
        makers: list[tuple[str, Callable[[], Worker]]] = []
        if self.jobs.pools is not None:
            # One set of workers per pool (E2, ADR-0021); each claims only its own pool's jobs.
            for name, spec in self.jobs.pools.pools.items():
                for index in range(1, spec.workers + 1):
                    control.add(f"{name}-{index}", name, index)
                    make = functools.partial(
                        worker, f"{worker_id}-{name}-{index}", name, spec.min_free_mib,
                        spec.guarded,
                    )  # fmt: skip
                    makers.append((f"{name}-{index}", make))
            poll_seconds = max(poll_seconds, POOL_POLL_SECONDS)
        else:
            for index in range(1, self.worker_count + 1):
                control.add(f"worker-{index}", None, index)
                make = functools.partial(
                    worker, f"{worker_id}-{index}" if self.worker_count > 1 else worker_id
                )
                makers.append((f"worker-{index}", make))
        control.load()  # the operator's saved scale and drain settings (E6)
        last_housekeeping = [0.0]
        last_published = [0.0]

        def housekeeping() -> None:
            # Erase expired job payloads; stop idle applications and keep running ones'
            # memory reservations alive.
            now = time.monotonic()
            if now - last_housekeeping[0] < self.housekeeping_seconds:
                return
            last_housekeeping[0] = now
            tasks: list[Callable[[], object]] = []
            if self.lifecycle is not None:
                tasks += [self.lifecycle.renew_reservations, self.lifecycle.reap_idle]
            tasks.append(lambda: self.jobs.purge_payloads(self.job_retention))
            if self.artifacts is not None:
                tasks.append(self.artifacts.sweep)  # expired, orphaned, interrupted artifacts
            for task in tasks:  # one that fails does not hold up the others
                if self._worker_stop.is_set():
                    return  # closing: start nothing on a database this gateway has let go of
                quietly("housekeeping", task)

        commands = CommandRunner(
            self.app_engine, self.clock, self.lifecycle, self.artifacts, self.jobs,
            self.job_retention, workers=control, emergency=self.emergency,
        )  # fmt: skip

        scheduler = (
            Scheduler(
                self.app_engine, self.clock, self.owners, self.service,
                idempotent=frozenset(
                    c.name for c in self.service.all_capabilities()
                    if "idempotency_key" in dict(c.input_schema.get("properties") or {})  # type: ignore[arg-type]
                ),
            )
            if self.schedules else None
        )  # fmt: skip

        def quietly(what: str, task: Callable[[], object]) -> None:
            try:
                task()
            except Exception as error:
                _logger.warning("%s error: %s", what, type(error).__name__)

        def publish() -> None:
            if time.monotonic() - last_published[0] >= WORKER_PUBLISH_SECONDS:
                last_published[0] = time.monotonic()
                control.publish()  # worker states for the console (E6)

        def every_second(what: str, task: Callable[[], object]) -> None:
            while not self._worker_stop.is_set():
                quietly(what, task)
                self._worker_stop.wait(1.0)

        # Each on its own thread: a slow one (a schedule waiting for its call, a sweep, an
        # application being stopped) never holds up another, least of all an emergency stop.
        background: dict[str, Callable[[], object]] = {
            "emergency": commands.run_emergency,
            "commands": commands.run_pending,  # operator requests (E1.3)
            "housekeeping": housekeeping,
            "worker-status": publish,
        }
        if self.keep_model and self.lifecycle is not None and self.lifecycle.has(TEXT_APP):
            background["keep-loaded"] = KeepLoaded(
                self.lifecycle, TEXT_APP, TEXT_MODEL,
                admits=self.heat.admits if self.heat is not None else lambda: True,
            )  # fmt: skip
        if scheduler is not None:
            background["scheduler"] = scheduler.run_due  # E5a: each as a direct call

        def loop(name: str, make: Callable[[], Worker]) -> None:
            # Drain, scale and restart act between jobs only: a running job is never cut short.
            worker = make()
            while not self._worker_stop.is_set():
                try:
                    self.jobs.reconcile()
                    if control.take_restart(name):
                        worker = make()
                    if not control.may_claim(name):
                        self._worker_stop.wait(poll_seconds)
                        continue
                    control.busy(name)
                    heard = self.jobs.submitted.rings
                    job = worker.run_once()
                    control.idle(name, job.state.value if job is not None else None)
                    if job is None and not self._worker_stop.is_set():
                        self.jobs.submitted.wait(heard, poll_seconds)
                except Exception as error:
                    control.idle(name, None)
                    _logger.warning("worker loop error: %s", type(error).__name__)
                    self._worker_stop.wait(poll_seconds)

        threads = [
            threading.Thread(target=loop, args=(name, make), name=f"{worker_id}-{name}",
                             daemon=True)
            for name, make in makers
        ]  # fmt: skip
        threads += [
            threading.Thread(target=every_second, args=(what, task), name=f"{worker_id}-{what}",
                             daemon=True)
            for what, task in background.items()
        ]  # fmt: skip
        for thread in threads:
            thread.start()
            self._worker_thread.append(thread)

    def close(self) -> None:
        self._worker_stop.set()
        for thread in self._worker_thread:
            thread.join(timeout=10)
        if self.worker_control is not None:
            try:
                self.worker_control.publish(stopped=True)
            except Exception as error:
                _logger.warning("worker status error: %s", type(error).__name__)
        if self.lifecycle is not None:
            self.lifecycle.stop_all()
        if self.app_state is not None:
            self.app_state.release_control()
        if self.presence is not None:
            self.presence.leave()
        for engine in (self.app_engine, self.query_engine):
            drain(engine)
        if self.viewer is not None and self.viewer.hr is not None:
            drain(self.viewer.hr.engine)


def drain(engine: Engine, seconds: float = 5.0) -> None:
    """Close an engine's connections, after a short wait for requests that still use one. A
    connection given back after ``dispose`` is closed by nobody and stays open in PostgreSQL."""
    in_use = getattr(engine.pool, "checkedout", lambda: 0)
    deadline = time.monotonic() + seconds
    while in_use() > 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    engine.dispose()


from pel_core.catalog import FORECAST_TOOLS as FORECAST_TOOLS  # noqa: E402 - shared list
from pel_core.catalog import all_groups as _all_groups  # noqa: E402
from pel_core.catalog import mark_open_world as _mark_open_world  # noqa: E402
from pel_core.catalog import tool_scopes as _tool_scopes  # noqa: E402

_egress_log = logging.getLogger("pel.egress")


def _hr_records(settings: Settings) -> HrRecords | None:
    """The HR managed view's own database role, or no HR view (fail closed) when it is not set
    up on this Spark (``make stack-up`` and ``tools/stack_roles.py``)."""
    try:
        engine = make_engine(settings, "hr")
    except Exception as error:
        _logger.warning("HR managed view off: %s", type(error).__name__)
        return None
    try:
        with engine.connect() as db:
            db.execute(text("SELECT count(*) FROM finance.hr_departments('')"))
    except Exception as error:
        engine.dispose()
        _logger.warning("HR managed view off: %s", type(error).__name__)
        return None
    return HrRecords(engine)


def _egress_record(
    destination: str, outcome: str, status: int | None, sent: int, received: int, seconds: float
) -> None:
    """Every egress request: destination id, outcome, status, sizes, time. Never a URL, token or
    body (ADR-0027)."""
    _egress_log.info("egress %s %s status=%s sent=%d received=%d %.2fs", destination, outcome,
                     status, sent, received, seconds)  # fmt: skip


def claim_rule(min_free_mib: int, heat: HeatGuard | None) -> Callable[[], bool] | None:
    """What a pool's worker asks before each claim (E2 memory floor, heat guard); None: always."""
    if not min_free_mib and heat is None:
        return None

    def may_claim() -> bool:
        if min_free_mib and meminfo_mib("MemAvailable") - DEFAULT_HEADROOM_MIB < min_free_mib:
            return False
        return heat is None or heat.admits()

    return may_claim


def _heat_guard(settings: Settings) -> HeatGuard | None:
    """The heat guard for the GPU pools; None when ``PEL_HEAT_GUARD`` is off."""
    if not settings.heat_guard:
        return None
    return HeatGuard(
        hold=settings.heat_hold_c,
        cool=settings.heat_cool_c,
        stop=settings.heat_stop_c,
        pause=settings.heat_pause_c,
    )


def _gpu_temperature() -> Callable[[], float | None]:
    """The GPU temperature from ``nvidia-smi``, read at most every 15 s; None if unavailable."""
    probe = SystemProbe()
    last: list[Any] = [0.0, None]

    def read() -> float | None:
        now = time.monotonic()
        if now - last[0] > 15:
            reading = probe.gpu().get("temperature.gpu")
            value = reading.value if reading is not None and reading.available else None
            last[:] = [now, float(value) if isinstance(value, int | float) else None]
        return last[1]  # type: ignore[no-any-return]

    return read


def _record_policy_version(engine: Engine, policies: PolicySet) -> None:
    documents = stable_json([contract_json(d) for d in policies.documents]).decode()
    with engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO pel.policy_versions (policy_hash, documents) "
                "VALUES (:hash, CAST(:documents AS jsonb)) ON CONFLICT (policy_hash) DO NOTHING"
            ),
            {"hash": policies.hash, "documents": documents},
        )


def build_real_gateway(
    settings: Settings,
    clock: Clock = utc_now,
    *,
    keys: IssuerKeys | None = None,
    adapters: Mapping[str, ApplicationAdapter] | None = None,
    vectors: QdrantStore | None = None,
    speech: Speech | None = None,
    video: Video | None = None,
    sandbox: AgentSandbox | None = None,
    egress_network: tuple[Resolver, Fetch] | None = None,
) -> RealGateway:
    """Wire the real-mode gateway. Raises StartupError if anything it depends on is not right;
    whatever was opened by then is closed again."""
    opened: list[Callable[[], None]] = []
    try:
        return _build_real_gateway(
            settings, clock, opened, keys=keys, adapters=adapters, vectors=vectors, speech=speech,
            video=video, sandbox=sandbox, egress_network=egress_network,
        )  # fmt: skip
    except BaseException:
        for undo in reversed(opened):
            undo()
        raise


def _build_real_gateway(
    settings: Settings,
    clock: Clock,
    opened: list[Callable[[], None]],
    *,
    keys: IssuerKeys | None,
    adapters: Mapping[str, ApplicationAdapter] | None,
    vectors: QdrantStore | None,
    speech: Speech | None,
    video: Video | None,
    sandbox: AgentSandbox | None,
    egress_network: tuple[Resolver, Fetch] | None,
) -> RealGateway:
    if settings.mode is not PelMode.REAL:
        raise StartupError("the real-mode gateway runs only with PEL_MODE=real")
    if settings.orchestrator == "k3s" and adapters is None:
        # Orchestrated mode (E6, ADR-0028) only on the owner-installed K3s, with the gateway's
        # narrow identity; never a silent fall-back to Docker. Checked before anything is opened.
        try:
            check_owner_only(settings.k3s_apps_kubeconfig)
        except SecretFileError:
            raise StartupError(
                "orchestrated mode: the K3s credential is missing or not owner-only"
            ) from None
        if not Kubectl(settings.k3s_apps_kubeconfig).ready():
            raise StartupError("orchestrated mode: K3s is not running (sudo systemctl start k3s)")
    try:
        policies = load_policy_set(settings.policy_dir)
        engine = CedarPolicyEngine(policies, clock=clock)
        signer = ReceiptSigner.from_file(settings.receipt_key_file)
        # Two connections are held for good (application control, gateway presence); each worker
        # and each background loop needs one now and then.
        app_engine = make_engine(settings, "app", pool_size=8)
        opened.append(app_engine.dispose)
        query_engine = make_engine(settings, "query")
        opened.append(query_engine.dispose)
        with app_engine.connect() as db:
            db.execute(text("SELECT 1 FROM pel.tenants LIMIT 1"))
        _record_policy_version(app_engine, policies)
        issuer = str(settings.issuer_url).rstrip("/")
        keys_from = str(settings.issuer_keys_url or settings.issuer_url).rstrip("/")
        keys = keys or IssuerKeys(keys_from)
        if keys.refresh() < 1:
            raise StartupError("the issuer publishes no usable signing key")
    except StartupError:
        raise
    except Exception as error:
        raise StartupError(f"cannot start: {type(error).__name__}") from None

    resolver = RegistryIdentityResolver(app_engine, clock, lambda: policies.version)
    verifier = RegistryTokenVerifier(
        JwtVerifier(issuer=issuer, audience=settings.resource_url, keys=keys, clock=clock),
        resolver,
        settings.resource_url,
    )
    try:
        pools = load_pools(settings.pool_file, POOLED_CAPABILITIES)
    except PoolError as error:
        app_engine.dispose()
        query_engine.dispose()
        raise StartupError(f"invalid worker pool file: {error}") from None
    if pools.deadline_for("vision_session") < VISION_MAX_MINUTES * 60 + COLD_START_SECONDS:
        app_engine.dispose()
        query_engine.dispose()
        raise StartupError("invalid worker pool file: vision_session deadline is too short")
    if pools.deadline_for(VOICE_SESSION) < VOICE_MAX_MINUTES * 60 + 60:
        app_engine.dispose()
        query_engine.dispose()
        raise StartupError("invalid worker pool file: voice_session deadline is too short")
    if settings.enable_speech and speech is None:
        engine_files = SpeechEngine()
        if not engine_files.installed():
            app_engine.dispose()
            query_engine.dispose()
            raise StartupError("speech is on, but its reviewed model files are not installed")
        speech = engine_files
    disk = DiskGuard(settings.artifact_dir.parent, settings.min_free_disk_mib)
    incidents = Incidents(app_engine, clock)

    def egress_record(
        destination: str,
        outcome: str,
        status: int | None,
        sent: int,
        received: int,
        seconds: float,
    ) -> None:
        _egress_record(destination, outcome, status, sent, received, seconds)
        if outcome in SEVERE_EGRESS:  # SSRF-shaped: an administrator alert (no job to quarantine)
            incidents.record("egress_refused", outcome)

    planner_switches = parse_switches(settings.planner_optimizations)  # ADR-0059
    job_store = PostgresJobStore(
        app_engine,
        clock,
        JobLimits(per_user=settings.job_limit_per_user, per_tenant=settings.job_limit_per_tenant),
        pools,
        disk=disk,
        cache=ExecutionCache(model_epoch(chosen=planner_switches))
        if settings.execution_cache
        else None,
    )
    lifecycle = None
    app_state = None
    documents: DocumentRegistry | None = None
    graphs: GraphStore | None = None
    capabilities: tuple[CapabilityDefinition, ...] = (
        *BUILTIN_CAPABILITIES,
        *PREDICATE_CAPABILITIES,
        *(c for c in JOB_CAPABILITIES
          if settings.enable_mock_jobs or c.name not in TEST_ONLY_CAPABILITIES),
        *ARTIFACT_CAPABILITIES,
    )  # fmt: skip
    artifact_store = ArtifactStore(
        app_engine, settings.artifact_dir, clock,
        quota_user_bytes=settings.artifact_quota_mib_per_user * 2**20,
        quota_total_bytes=settings.artifact_quota_mib_total * 2**20,
        disk=disk,
    )  # fmt: skip
    frames: LiveFrames | None = None
    extractor = ConfinedSandbox(Path.home() / ".local/share/mcp-pel/work/extract")
    presentation_tools = None
    if extractor.healthy():  # E5a (ADR-0025): .pptx parsed only inside the confined sandbox
        capabilities = (*capabilities, EXTRACT_PRESENTATION)
        presentation_tools = PresentationTools(artifact_store, extractor)
    grant_key: list[Ed25519PublicKey] = []  # the workers' grant key, set by start_worker

    def isolate(app_id: str, adapter: ApplicationAdapter) -> ApplicationAdapter:
        reviewed = isinstance(adapter, (OllamaAdapter, VllmAdapter, ComfyUIAdapter))
        if (
            not reviewed
            or getattr(adapter, "_transport", None) is not None
            or app_id not in STEP_APPS
        ):
            return adapter
        return IsolatedAdapter(
            adapter, app_id, lambda: grant_key[0] if grant_key else None,
            Path.home() / ".local" / "share" / "mcp-pel" / "work" / "steps",
        )  # fmt: skip

    presence = GatewayPresence(app_engine, clock)
    opened.append(presence.leave)
    try:
        # No step of this gateway runs yet: whatever is left belonged to one that crashed.
        presence.enter()
    except Exception as error:
        raise StartupError(f"cannot clean up after a crash: {type(error).__name__}") from None
    if settings.enable_local_inference or adapters is not None:
        app_state = PostgresAppStateStore(app_engine, clock)
        apps: dict[str, ApplicationAdapter] = (
            dict(adapters)
            if adapters is not None
            else {
                TEXT_APP: OllamaAdapter(profile=app_profile(TEXT_APP, settings.orchestrator)),
                PLANNER_APP: VllmAdapter(
                    profile=app_profile(PLANNER_APP, settings.orchestrator),
                    reviewed_profile=app_profile(PLANNER_APP, "standalone"),
                    switches=planner_switches,
                ),
                # The reviewed fallback planner, only where its weights and hashes are present.
                **(
                    {FALLBACK_APP: fallback}
                    if (fallback := VllmAdapter.for_app(FALLBACK_APP))
                    .check_compatibility()
                    .compatible
                    else {}
                ),
                # F2 (ADR-0034): TensorRT-LLM, only where its weights and reviewed hashes are.
                **(
                    {TRTLLM_APP: trtllm}
                    if (trtllm := TrtllmAdapter()).check_compatibility().compatible
                    else {}
                ),
                **(
                    {
                        IMAGE_APP: ComfyUIAdapter(
                            profile=app_profile(IMAGE_APP, settings.orchestrator),
                            # The K3s pod has the image checkpoint only (its profile), no video.
                            video=placement(IMAGE_APP, settings.orchestrator) == "docker",
                        )
                    }
                    if settings.enable_image_generation
                    else {}
                ),
            }
        )
        # W3 (ADR-0038): the video tools exist only where the Wan 2.2 files are installed (their
        # hashes are checked before ComfyUI starts, by the adapter's compatibility check).
        image_adapter = apps.get(IMAGE_APP)
        video_on = bool(
            image_adapter is not None
            and getattr(image_adapter, "video_installed", None)
            and image_adapter.video_installed()  # type: ignore[attr-defined]
        )
        if settings.isolate_adapter_steps:
            # Each model, document and image step runs in a confined process (ADR-0029); the
            # control plane (start, stop, health) stays here. Stand-ins with a test transport
            # cannot cross a process and stay in-process (service tests only).
            apps = {app_id: isolate(app_id, adapter) for app_id, adapter in apps.items()}
            confined = any(isinstance(a, IsolatedAdapter) for a in apps.values())
            if confined and not user_scopes_available():
                # The steps' memory, CPU and process caps need systemd user scopes: refuse to
                # start rather than run model steps uncapped (remediation R4).
                app_engine.dispose()
                query_engine.dispose()
                raise StartupError("per-step memory and CPU caps cannot be enforced here")
        lifecycle = LifecycleManager(
            apps,
            clock,
            ResourceLedger(app_engine, clock),
            app_state,
        )
        try:
            if not app_state.claim_control():
                raise StartupError("another gateway controls the applications on this Spark")
            recovered = lifecycle.recover()
        except StartupError:
            app_engine.dispose()
            query_engine.dispose()
            raise
        except Exception as error:
            app_state.release_control()
            app_engine.dispose()
            query_engine.dispose()
            raise StartupError(f"cannot recover applications: {type(error).__name__}") from None
        if recovered:
            _logger.warning("stopped applications left running: %s", ", ".join(recovered))
        if TEXT_APP in apps:
            capabilities = (*capabilities, *INFERENCE_CAPABILITIES, *VISION_CAPABILITIES)
            capabilities = (*capabilities, *EMBEDDING_CAPABILITIES)  # own text only (F1)
            if settings.enable_live_vision and settings.enable_viewer:
                capabilities = (*capabilities, *LIVE_VISION_CAPABILITIES)
                frames = LiveFrames()
        if PLANNER_APP in apps:
            capabilities = (*capabilities, *PLANNER_CAPABILITIES)
        if IMAGE_APP in apps:
            capabilities = (*capabilities, *IMAGE_GENERATION_CAPABILITIES)
            if video_on:
                capabilities = (*capabilities, *VIDEO_CAPABILITIES)
        if TEXT_APP in apps and (vectors is not None or settings.enable_documents):
            try:
                vectors = vectors or QdrantStore(
                    api_key=read_secret(settings.secrets_dir, "qdrant_api_key"),
                    base_url=f"http://127.0.0.1:{settings.qdrant_port}",
                )
                vectors.ensure_collection()
            except Exception as error:
                if app_state is not None:
                    app_state.release_control()
                app_engine.dispose()
                query_engine.dispose()
                raise StartupError(
                    f"cannot reach the vector store: {type(error).__name__}"
                ) from None
            documents = DocumentRegistry(app_engine, clock)
            graphs = GraphStore(app_engine, clock)
            capabilities = (
                *capabilities, *DOCUMENT_CAPABILITIES, *KNOWLEDGE_CAPABILITIES,
                *COLLECTION_CAPABILITIES,
            )  # fmt: skip
    job_tools = JobTools(job_store, artifacts=artifact_store)

    def owner_is_live(ctx: TrustedContext, job: Job) -> bool:
        """The registry's word on the caller now, under the job's own grant (never a newer one)."""
        return resolver.resolve_job_owner(
            user_id=ctx.user_id, tenant_id=ctx.tenant_id, agent_id=ctx.agent_id,
            client_id=ctx.client_id, grant_id=job.grant_id, job_id=job.id,
            until=clock() + timedelta(minutes=1),
        ) is not None  # fmt: skip

    job_tools.owner_is_live = owner_is_live
    # W3 video (ADR-0038): 480p always; 720p only when the owner turns it on (two freezes).
    job_tools.video_resolutions = ("480p", "720p") if settings.video_allow_720p else ("480p",)
    capabilities = (*capabilities, *ANALYSIS_CAPABILITIES)  # confined readers (F1, ADR-0033)
    # E5b (ADR-0027): the egress gateway, off unless switched on.
    extra_tools: dict[str, Any] = {}
    if video is None and VideoReader.installed():
        video = VideoReader()
    if video is not None:  # ADR-0051: ffmpeg inside a confined step
        video_tools = RecordedVideoTools(job_tools, artifact_store)
        capabilities = (*capabilities, *VIDEO_PART_CAPABILITIES)
        extra_tools[PROCESS_VIDEO] = video_tools.process_video
        if lifecycle is not None and lifecycle.has(TEXT_APP):
            capabilities = (*capabilities, *VIDEO_ANALYSIS_CAPABILITIES)
            extra_tools[ANALYZE_VIDEO] = video_tools.analyze_video
    voice: LiveVoice | None = None
    if settings.enable_speech:  # A1 (ADR-0050): confined steps on the processor
        speech_tools = SpeechTools(job_tools, artifact_store)
        capabilities = (*capabilities, *AUDIO_CAPABILITIES)
        extra_tools[TRANSCRIBE_AUDIO] = speech_tools.transcribe_audio
        extra_tools[GENERATE_AUDIO] = speech_tools.generate_audio
        if settings.enable_workspace:  # a person's microphone opens only in the workspace
            voice = LiveVoice()
            capabilities = (*capabilities, *VOICE_CAPABILITIES)
            extra_tools["start_voice_session"] = speech_tools.start_voice_session
            extra_tools["stop_voice_session"] = speech_tools.stop_voice_session
    backend_tools: BackendTools | None = None
    if lifecycle is not None:  # F2 (ADR-0034): the local inference backends and their suites
        job_tools.waits_for_start = lifecycle.waits_for_start
        backend_tools = BackendTools(lifecycle, job_tools)
        capabilities = (*capabilities, *BACKEND_CAPABILITIES)
        extra_tools[LIST_INFERENCE_BACKENDS.name] = backend_tools.list_inference_backends
        extra_tools[COMPARE_INFERENCE_BACKENDS.name] = backend_tools.compare_inference_backends
        if any(lifecycle.has(b) for b in SUITE_APPS):
            capabilities = (*capabilities, *SUITE_CAPABILITIES)
            extra_tools[BENCHMARK_MODEL.name] = backend_tools.benchmark_model
            extra_tools[EVALUATE_MODEL.name] = backend_tools.evaluate_model
    notifier: TelegramNotifier | None = None
    notify_owner: str | None = None
    if settings.enable_egress:
        try:
            destinations = load_destinations(settings.egress_destinations)
            owner = load_owner_egress(settings.owner_egress)
        except (DestinationError, OSError, ValueError) as error:
            if app_state is not None:
                app_state.release_control()
            app_engine.dispose()
            query_engine.dispose()
            raise StartupError(f"invalid egress configuration: {error}") from None
        if owner.calendar is not None:
            destinations["calendar"] = owner.calendar
        egress = (
            EgressClient(destinations, record=egress_record)
            if egress_network is None
            else EgressClient(destinations, record=egress_record, resolver=egress_network[0],
                              fetch=egress_network[1])  # tests: a stand-in internet
        )  # fmt: skip
        feeds = {d.id: d.description for d in destinations.values() if d.kind == "feed"}
        if feeds and extractor.healthy():
            capabilities = (*capabilities, news_capability(sorted(feeds)))
            extra_tools[READ_NEWS_FEEDS] = NewsTools(egress, feeds, extractor).read_news_feeds
        if owner.telegram_chat_id is not None and owner.telegram_user is not None:
            telegram = TelegramNotifier(
                egress, settings.telegram_token_file, owner.telegram_chat_id
            )
            notifier, notify_owner = telegram, owner.telegram_user
            capabilities = (*capabilities, SEND_AGENT_NOTIFICATION)
            extra_tools[SEND_NOTIFICATION] = NotificationTools(
                job_tools, ApprovalStore(app_engine, clock), lambda: telegram.ready,
                owner.telegram_user,
            ).send_agent_notification  # fmt: skip
        if owner.calendar is not None and owner.calendar_user is not None and extractor.healthy():
            capabilities = (*capabilities, PROPOSE_MEETING_TIMES)
            extra_tools[PROPOSE_MEETING_TIMES.name] = MeetingTools(
                egress, extractor, owner.calendar_user, clock
            ).propose_meeting_times
    private_apis: dict[str, PrivateApi] = {}
    if settings.enable_private_apis:  # ADR-0052: registered applications on this computer
        try:
            private_apis = load_apis(settings.private_api_dir, frozenset({
                settings.port, settings.console_port, settings.db_port, settings.qdrant_port,
                *(port for port, _ in APPS.values()),
            }))  # fmt: skip
        except PrivateApiError as error:
            if app_state is not None:
                app_state.release_control()
            app_engine.dispose()
            query_engine.dispose()
            raise StartupError(f"cannot enable private APIs: {error}") from None
    api_tools: PrivateApiTools | None = None
    if private_apis:
        api_tools = PrivateApiTools(job_tools, private_apis, ApprovalStore(app_engine, clock))
        capabilities = (*capabilities, *private_api_capabilities(private_apis))
        extra_tools["list_private_apis"] = api_tools.list_private_apis
        extra_tools[INVOKE_PRIVATE_API] = api_tools.invoke_private_api
    automation: dict[str, AutomationTarget] = {}
    automation_sessions = None
    if settings.enable_automation:  # ADR-0048: reviewed targets only, simulated for now
        try:
            automation = load_targets(settings.automation_dir)
            longest = max((t.longest_seconds for t in automation.values()), default=0)
            if pools.deadline_for(EXECUTE_BROWSER_TASK) < longest:
                raise TargetError("the job deadline is shorter than a target's limits")
        except TargetError as error:
            if app_state is not None:
                app_state.release_control()
            app_engine.dispose()
            query_engine.dispose()
            raise StartupError(f"cannot enable automation: {error}") from None
    if automation:
        automation_sessions = AutomationSessions()
        automation_tools = AutomationTools(
            job_tools, automation, ApprovalStore(app_engine, clock), automation_sessions
        )
        capabilities = (*capabilities, *AUTOMATION_CAPABILITIES)
        extra_tools |= {c.name: getattr(automation_tools, c.name) for c in AUTOMATION_CAPABILITIES}
    # E7 (ADR-0026): what to expect before starting a job tool, measured and rounded.
    forecast = Forecast(
        app_engine, clock, lifecycle=lifecycle, pools=pools, gpu_temperature=_gpu_temperature()
    )
    try:
        templates = load_templates(
            settings.workflow_dir, {c.name: c for c in capabilities}, skip_unavailable=True
        )
    except TemplateError as error:
        if app_state is not None:
            app_state.release_control()
        app_engine.dispose()
        query_engine.dispose()
        raise StartupError(f"invalid workflow template: {error}") from None
    workflow_tools = None
    if templates:
        capabilities = (*capabilities, *workflow_capabilities(templates))
        workflow_tools = WorkflowTools(
            job_tools, templates, ApprovalStore(app_engine, clock), forecast=forecast
        )
    profiles: dict[str, AgentProfile] = {}
    repositories: dict[str, CodeRepository] = {}
    agent_tools = None
    if settings.enable_agents and lifecycle is not None and lifecycle.has(PLANNER_APP):
        try:
            profiles = load_profiles(
                settings.agent_dir, frozenset(c.name for c in capabilities), skip_unavailable=True
            )
            longest = max((p.max_seconds for p in profiles.values()), default=0)
            if job_store.pools is not None and (
                job_store.pools.deadline_for("run_agent") < longest + COLD_START_SECONDS
            ):  # a profile's own limit must fit inside its job's deadline (R2)
                raise StartupError("invalid worker pool file: run_agent deadline is too short")
            if any(p.coding for p in profiles.values()):
                repositories = load_repositories(settings.code_repositories)
                if not repositories:
                    # A coder with nothing to work on is not offered (ADR-0023).
                    profiles = {k: p for k, p in profiles.items() if not p.coding}
            if any(COMPUTE in p.tools or RUN_TESTS in p.tools for p in profiles.values()):
                if sandbox is None:
                    sandbox = (
                        ConfinedSandbox(Path.home() / ".local/share/mcp-pel/work/compute")
                        if settings.agent_sandbox == "confined"
                        else OpenShellSandbox(OpenShellConfig.default(Path.cwd()))
                    )
                if not sandbox.healthy():
                    raise StartupError(f"the {settings.agent_sandbox} agent sandbox is not healthy")
                left = sandbox.reap()
                if left:
                    _logger.warning("deleted %d agent sandboxes left behind", left)
        except (ProfileError, StartupError, RepositoryError) as error:
            if app_state is not None:
                app_state.release_control()
            app_engine.dispose()
            query_engine.dispose()
            raise StartupError(f"cannot enable agents: {error}") from None
        if profiles:
            capabilities = (*capabilities, *agent_capabilities(profiles))
            code = None
            if repositories:
                capabilities = (*capabilities, apply_code_change_capability())
                code = CodeAccess(
                    repositories, engine, ChangeStore(app_engine, clock),
                    ApprovalStore(app_engine, clock),
                )  # fmt: skip
            agent_tools = AgentTools(job_tools, profiles, code)
    # get_job_result declares every result shape enabled here (R20).
    extra_results: list[dict[str, Any]] = [ANALYSIS_RESULT]
    if any(c.name == BENCHMARK_MODEL.name for c in capabilities):
        extra_results.append(SUITE_RESULT)
    if any(c.name == GENERATE_EMBEDDINGS.name for c in capabilities):
        extra_results.append(EMBEDDINGS_RESULT)
    if documents is not None:
        extra_results += [INDEX_RESULT, SEARCH_RESULT, ANSWER_RESULT, *KNOWLEDGE_RESULTS,
                          *READING_RESULTS]  # fmt: skip
    if any(c.name == "generate_video" for c in capabilities):
        extra_results.append(VIDEO_RESULT)
    if private_apis:
        extra_results.append(private_api_result(private_apis))
    if PROCESS_VIDEO in extra_tools:
        extra_results.append(VIDEO_PART_RESULT)
    if ANALYZE_VIDEO in extra_tools:
        extra_results.append(VIDEO_ANALYSIS_RESULT)
    if automation:
        extra_results.append(BROWSER_TASK_RESULT)
    if templates:
        extra_results.append(workflow_result_schema(templates))
    if frames is not None:
        extra_results.append(VISION_SESSION_RESULT)
    if settings.enable_speech:
        extra_results += [TRANSCRIPT_RESULT, AUDIO_RESULT]
    if voice is not None:
        extra_results.append(VOICE_SESSION_RESULT)
    # The ask result names every result shape a planned step can release (final stabilization).
    ask_results = [LIST_ARTIFACTS.output_schema]
    if documents is not None:
        ask_results += [SEARCH_RESULT, ANSWER_RESULT, LIST_DOCUMENTS.output_schema]
        ask_results.append(LIST_COLLECTIONS.output_schema)
        ask_results += [QUERY_KNOWLEDGE_GRAPH.output_schema, *KNOWLEDGE_RESULTS]
    ask_results += [c.output_schema for c in capabilities
                    if c.name in {"list_agents", "list_workflows"}]  # fmt: skip
    full_ask = ask_result_schema(*ask_results)
    capabilities = tuple(
        job_result_capability(*extra_results, ask=full_ask) if c.name == "get_job_result"
        else ask_capability(full_ask) if c.name == ASK
        else c
        for c in capabilities
    )  # fmt: skip
    job_tools_offered = [c.name for c in capabilities if c.name in FORECAST_TOOLS]
    forecast_tools = None
    if job_tools_offered:
        capabilities = (*capabilities, estimate_capability(job_tools_offered))
        forecast_tools = ForecastTools(forecast, engine, job_tools_offered)
    # F1 (ADR-0033): what the caller may do, receive and use; answers about the caller only.
    capabilities = (*capabilities, *SELF_SERVICE_CAPABILITIES, PREVIEW_EXECUTION)
    purposes = requestable_purposes(policies)
    if purposes:  # people may ask the owner for a grant; only pelctl decides (F1)
        capabilities = (*capabilities, *access_capabilities(sorted(purposes)))
        access = AccessTools(AccessRequests(app_engine, clock, dict(purposes)))
        extra_tools["request_access"] = access.request_access
        extra_tools["get_access_status"] = access.get_access_status
    if settings.enable_bridge:  # D1 (ADR-0043): reviewed downstream MCP servers, confined
        bridge = BridgeTools(
            load_servers(settings.bridge_dir),
            Path.home() / ".local/share/mcp-pel/work/bridge",
            record_incident=lambda kind, reason, capability: incidents.record(
                kind,
                reason,
                capability=capability,
            ),
        )
        capabilities = (*capabilities, *bridge.capabilities())
        extra_tools.update(bridge.handlers())
    emergency = EmergencyState(app_engine, clock)
    if lifecycle is not None:
        lifecycle.halted = emergency.active
    self_service = SelfServiceTools(
        engine, PostgresSources(app_engine), {signer.key_id: signer.public_key},
        lifecycle=lifecycle, forecast=forecast, emergency_stop=emergency.active,
    )  # fmt: skip
    if notifier is not None:  # get_job_result declares the notification job's result too
        capabilities = tuple(
            job_result_capability(*extra_results, NOTIFY_RESULT, ask=full_ask)
            if c.name == "get_job_result" else c
            for c in capabilities
        )  # fmt: skip
    schedulable = {c.name: c.input_schema for c in capabilities if c.name in SCHEDULABLE}
    schedule_tools = None
    if schedulable:  # E5a (ADR-0025): only when there is work a schedule could start
        capabilities = (*capabilities, *schedule_capabilities(schedulable))
        schedule_tools = ScheduleTools(ScheduleStore(app_engine, clock), engine, schedulable)
    capabilities = _mark_open_world(capabilities, templates)
    live_texts = LiveTexts() if settings.stream_text_answers else None
    service = GatewayService(
        live_texts=live_texts,
        incidents=incidents,
        emergency_stop=emergency.active,
        tool_scopes=_tool_scopes(),  # applications' ceilings by catalog group (ADR-0045)
        registry=CapabilityRegistry(capabilities),
        policy=engine,
        store=PostgresFinanceStore(query_engine),
        release_guard=ReleaseGuard(clock),
        committer=PostgresReleaseCommitter(app_engine, signer, clock),
        audit=PostgresAuditLog(app_engine),
        clock=clock,
        policy_hash=policies.hash,
        job_tools=job_tools,
        artifact_tools=ArtifactTools(artifact_store, video),
        workflow_tools=workflow_tools,
        agent_tools=agent_tools,
        vision_tools=VisionTools(job_tools, frames) if frames is not None else None,
        schedule_tools=schedule_tools,
        presentation_tools=presentation_tools,
        forecast_tools=forecast_tools,
        self_service=self_service,
        preview_tools=PreviewTools(
            templates, forecast, None if api_tools is None else api_tools.only_reads
        ),
        extra_tools=extra_tools,
        document_tools=(
            DocumentTools(
                job_tools,
                documents,
                vectors,
                CollectionStore(app_engine, clock),
                graphs,
                artifact_store,
            )
            if documents is not None and vectors is not None
            else None
        ),
    )
    if backend_tools is not None:  # each caller sees the backends behind their own tools (F2)
        backend_tools.bind(service.permits)
    auth = AuthSettings(
        issuer_url=AnyHttpUrl(issuer),
        resource_server_url=AnyHttpUrl(settings.resource_url),
        required_scopes=[GATEWAY_SCOPE],
        validate_token_resource=True,
    )
    app = build_asgi_app(build_mcp_server(service, resolver), verifier, auth, settings.public_host)
    viewer = None
    if settings.enable_viewer:
        try:
            viewer = build_viewer(
                settings, clock, keys=keys, resolver=resolver, policy=engine,
                artifacts=artifact_store, audit=PostgresAuditLog(app_engine), frames=frames,
                hr=_hr_records(settings),
                decks=presentation_tools.slide_text if presentation_tools is not None else None,
            )  # fmt: skip
        except Exception as error:
            if app_state is not None:
                app_state.release_control()
            app_engine.dispose()
            query_engine.dispose()
            raise StartupError(f"cannot enable the viewer: {type(error).__name__}") from None
        hosts = [f"127.0.0.1:{settings.port}", "127.0.0.1", "localhost"]
        if tailnet_origin(settings):  # the tailnet name, through tailscale serve (ADR-0024)
            hosts.append(settings.public_host)
        app.router.routes.append(Mount("/viewer", app=viewer.app(hosts)))
    workspace = None
    if settings.enable_workspace:  # W1 (ADR-0035): on the same authorization path as MCP
        try:
            workspace = build_workspace(
                settings, clock, keys=keys, resolver=resolver, service=service, policy=engine,
                preferences=PostgresPreferences(app_engine, clock),
                audit=PostgresAuditLog(app_engine),
                conversations=PostgresConversations(app_engine, clock), voice=voice,
                artifacts=artifact_store,
            )  # fmt: skip
        except Exception as error:
            if app_state is not None:
                app_state.release_control()
            app_engine.dispose()
            query_engine.dispose()
            raise StartupError(f"cannot enable the workspace: {type(error).__name__}") from None
        hosts = [f"127.0.0.1:{settings.port}", "127.0.0.1", "localhost"]
        if tailnet_origin(settings):  # the tailnet name, through tailscale serve
            hosts.append(settings.public_host)
        app.router.routes.append(Mount("/workspace", app=workspace.app(hosts)))
    if settings.enable_app_api:  # AP2 (ADR-0045): the same call path; loopback only for now
        api = ApplicationApi(
            verifier=JwtVerifier(issuer=issuer, audience=settings.api_resource_url, keys=keys,
                                 clock=clock, required_scope=API_SCOPE),
            resolver=resolver, service=service,
            groups={c.name: title for title, _, defined in _all_groups()[0] for c in defined},
            audit=PostgresAuditLog(app_engine), clock=clock,
            sessions_of=workspace.sessions_of if workspace is not None else None,
        )  # fmt: skip
        conversations = PostgresConversations(app_engine, clock)  # AP3: the workspace's rows
        api.chat = AppChat(
            ConversationManager(conversations, service,
                                retention_days=settings.workspace_retention_days, clock=clock),
            conversations, engine, PostgresPreferences(app_engine, clock), api.record,
        )  # fmt: skip
        app.router.routes.append(
            Mount("/api", app=api.app([f"127.0.0.1:{settings.port}", "127.0.0.1", "localhost"]))
        )
    app.router.routes.extend(health_routes(app_engine, keys))
    return RealGateway(
        grant_key=grant_key,
        incidents=incidents,
        app=app,
        service=service,
        app_engine=app_engine,
        query_engine=query_engine,
        policies=policies,
        signer=signer,
        jobs=job_store,
        owners=resolver,
        policy_engine=engine,
        clock=clock,
        lifecycle=lifecycle,
        app_state=app_state,
        artifacts=artifact_store,
        workflows=templates,
        agents=profiles,
        sandbox=sandbox if profiles else None,
        repositories=repositories if profiles else {},
        frames=frames,
        private_apis=private_apis,
        secrets_dir=settings.secrets_dir,
        video=video,
        speech=speech if settings.enable_speech else None,
        voice=voice,
        automation=automation,
        automation_sessions=automation_sessions,
        schedules=bool(schedulable),
        forecast=forecast,
        notifier=notifier,
        notify_owner=notify_owner,
        viewer=viewer,
        workspace=workspace,
        emergency=emergency,
        presence=presence,
        planner_extended=settings.planner_extended,
        keep_model=settings.keep_text_model_loaded,
        live_texts=live_texts,
        heat=_heat_guard(settings),
        documents=documents,
        graphs=graphs,
        vectors=vectors if documents is not None else None,
        job_retention=timedelta(hours=settings.job_payload_retention_hours),
    )
