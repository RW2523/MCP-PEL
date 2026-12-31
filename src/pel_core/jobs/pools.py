"""Worker pools and priorities (E2, ADR-0021).

A reviewed file maps every job capability to one pool and a base priority, and gives each pool
its worker count, running cap, queued cap and the free memory it needs before claiming. Pools and
priorities are server configuration: no caller can choose them.

Loading refuses anything ambiguous: an unknown pool, a capability mapped to an undefined pool, a
job capability left unmapped, a mapped capability that is not a job, a pool with capabilities but
no workers (its jobs would queue for ever), or a running cap below the worker count. Each
capability also states its own deadline and whether it may be re-run after a lost worker
(remediation R2, R3).
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PoolName = Literal[
    "llm", "embeddings", "ocr", "vision", "audio", "video", "analytics", "training", "agent",
    "simulation", "cpu", "automation", "voice",
]  # fmt: skip
POOL_NAMES: tuple[str, ...] = PoolName.__args__  # type: ignore[attr-defined]
JOB_CAPABILITIES: frozenset[str] = frozenset({
    "mock_long_task", "generate_text", "ask", "analyze_image", "generate_image",
    "index_document", "search_documents", "answer_from_documents", "run_workflow", "run_agent",
    "apply_code_change", "vision_session", "send_agent_notification",
    "analyze_document", "generate_embeddings",  # F1 (ADR-0033)
    "benchmark_model", "evaluate_model",  # F2 (ADR-0034)
    "build_knowledge_graph", "answer_from_graph",  # W3 (ADR-0037)
    "summarize_documents", "compare_documents",  # ADR-0056
    "generate_structured_output",  # ADR-0047
    "generate_video", "generate_video_from_image",  # W3 (ADR-0038)
    "execute_browser_task",  # NOCA step N1 (ADR-0048)
    "transcribe_audio", "generate_audio", "voice_session",  # A1 speech (ADR-0050)
    "analyze_video", "process_video", "invoke_private_api",  # recorded video (ADR-0051)
})  # fmt: skip
"""Every capability that runs as a durable job. A test pins it to the handlers' constants."""
DEFAULT_POOL = "cpu"
DEFAULT_PRIORITY = 5
DEFAULT_DEADLINE_SECONDS = 600
"""Only for a store built without a pool file (tests); the gateway always has one."""
MAX_PRIORITY = 9


class PoolError(ValueError):
    """The pool file is missing, malformed or inconsistent with the job capabilities."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PoolSpec(_Strict):
    workers: Annotated[int, Field(ge=0, le=8)]
    max_running: Annotated[int, Field(ge=0, le=16)]
    max_queued: Annotated[int, Field(ge=1, le=10_000)] = 256
    min_free_mib: Annotated[int, Field(ge=0, le=262_144)] = 0
    """Workers in this pool do not claim while MemAvailable minus headroom is below this."""
    uses_gpu: bool = False
    """Its jobs run on the GPU: they wait while the Spark is hot and stop before it overheats
    (heat guard, ``pel_core.system.heat``)."""
    heat_guard: bool = False
    """The same guard for a pool that runs a model on the processor (speech, ADR-0050): the whole
    board gets hot, whichever part does the work."""

    @property
    def guarded(self) -> bool:
        return self.uses_gpu or self.heat_guard


class CapabilitySpec(_Strict):
    pool: PoolName
    priority: Annotated[int, Field(ge=0, le=MAX_PRIORITY)] = DEFAULT_PRIORITY
    deadline_seconds: Annotated[int, Field(ge=60, le=7_200)]
    """From submission to the end of the job (remediation R2): each capability states its own;
    no caller can change it."""
    replay_after_worker_loss: bool = False
    """Whether a job whose worker was lost may run again (R3). Only for work with no durable
    effect: an earlier attempt of anything else may already have released values, stored files
    or sent a message, so its outcome is uncertain and it fails as ``worker_lost`` instead."""
    reuse_seconds: Annotated[int, Field(ge=0, le=86_400)] = 0
    """D1 execution cache (ADR-0041): for how long an identical request by the same person,
    under the same grant, roles, purpose, policy, models and data, reuses this capability's
    result. 0 (the default) never reuses."""

    @model_validator(mode="after")
    def _reuse_only_safe_work(self) -> Self:
        if self.reuse_seconds and not self.replay_after_worker_loss:
            raise ValueError("only replayable work (no durable effect) may be reused")
        return self


class PoolConfig(_Strict):
    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    version: Annotated[int, Field(ge=1)]
    description: Annotated[str, Field(max_length=400)] = ""
    aging_seconds: Annotated[int, Field(ge=10, le=86_400)] = 300
    """A queued job's priority rises by one for each of these it has waited (up to 9)."""
    pools: dict[PoolName, PoolSpec]
    capabilities: dict[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")], CapabilitySpec]

    def pool_for(self, capability: str) -> str:
        spec = self.capabilities.get(capability)
        return spec.pool if spec is not None else DEFAULT_POOL

    def priority_for(self, capability: str) -> int:
        spec = self.capabilities.get(capability)
        return spec.priority if spec is not None else DEFAULT_PRIORITY

    def deadline_for(self, capability: str) -> int:
        spec = self.capabilities.get(capability)
        return spec.deadline_seconds if spec is not None else DEFAULT_DEADLINE_SECONDS

    def replayable(self, capability: str) -> bool:
        spec = self.capabilities.get(capability)
        return spec.replay_after_worker_loss if spec is not None else False

    def reuse_seconds(self, capability: str) -> int:
        spec = self.capabilities.get(capability)
        return spec.reuse_seconds if spec is not None else 0

    def capabilities_in(self, pool: str) -> list[str]:
        return sorted(c for c, spec in self.capabilities.items() if spec.pool == pool)

    def check(self, job_capabilities: Iterable[str]) -> None:
        known = set(job_capabilities)
        unmapped = known - set(self.capabilities)
        if unmapped:
            raise PoolError(f"job capabilities without a pool: {sorted(unmapped)}")
        extra = set(self.capabilities) - known
        if extra:
            raise PoolError(f"pool file maps capabilities that are not jobs: {sorted(extra)}")
        for capability, spec in self.capabilities.items():
            if spec.pool not in self.pools:
                raise PoolError(f"{capability} is mapped to undefined pool {spec.pool}")
        for name, pool in self.pools.items():
            used = bool(self.capabilities_in(name))
            if used and pool.workers == 0:
                raise PoolError(f"pool {name} has capabilities but no workers")
            if not used and pool.workers:
                raise PoolError(f"pool {name} has workers but no capabilities")
            if pool.max_running < pool.workers:
                raise PoolError(f"pool {name}: max_running is below its worker count")


def load_pools(path: Path, job_capabilities: Iterable[str]) -> PoolConfig:
    try:
        with path.open("rb") as handle:
            config = PoolConfig.model_validate(tomllib.load(handle))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise PoolError(f"invalid pool file {path.name}: {type(error).__name__}") from None
    if config.id != path.stem:
        raise PoolError("pool file id must match its file name")
    config.check(job_capabilities)
    return config
