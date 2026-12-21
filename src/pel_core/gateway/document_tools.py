"""Handlers for the document capabilities (P5.3). Long work (embedding, search, answers) runs as
jobs; listing and deletion are direct. Ownership and sharing come from the registry."""

from __future__ import annotations

import contextlib
from typing import Annotated, Any, Literal

from pydantic import Field, JsonValue

from pel_core.documents import DocumentRegistry
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools, _not_yours
from pel_core.guard import parse_arguments
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.vector import QdrantError, QdrantStore

Payload = dict[str, JsonValue]
Role = Literal["financial_analyst", "employee", "hr_admin"]


class IndexRequest(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]
    share_with_roles: Annotated[list[Role], Field(max_length=3)] = Field(default_factory=list)
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class SearchRequest(Contract):
    query: Annotated[str, Field(min_length=1, max_length=500)]
    top_k: Annotated[int, Field(ge=1, le=10)] = 5
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class AnswerRequest(Contract):
    question: Annotated[str, Field(min_length=1, max_length=500)]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class DocumentRef(Contract):
    document_id: Annotated[str, Field(pattern=r"^doc-[0-9a-f]{32}$")]


class NoArguments(Contract):
    pass


class DocumentTools:
    def __init__(self, jobs: JobTools, registry: DocumentRegistry, vectors: QdrantStore) -> None:
        self._jobs = jobs
        self._registry = registry
        self._vectors = vectors

    def index_document(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(IndexRequest, arguments)
        if not set(request.share_with_roles) <= set(ctx.roles):
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        return self._jobs.submit_job(
            ctx,
            "index_document",
            {
                "artifact_id": request.artifact_id,
                "share_with_roles": list(request.share_with_roles),
            },
            request.wait_seconds,
        )

    def search_documents(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(SearchRequest, arguments, max_bytes=4_000)
        return self._jobs.submit_job(
            ctx, "search_documents", {"query": request.query, "top_k": request.top_k},
            request.wait_seconds,
        )  # fmt: skip

    def answer_from_documents(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(AnswerRequest, arguments, max_bytes=4_000)
        return self._jobs.submit_job(
            ctx, "answer_from_documents", {"question": request.question}, request.wait_seconds
        )

    def list_documents(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(NoArguments, arguments)
        listed: list[JsonValue] = []
        for d in sorted(self._registry.visible(ctx).values(), key=lambda d: d.id)[:200]:
            roles: list[JsonValue] = list(d.shared_roles)
            listed.append(
                {
                    "document_id": d.id,
                    "label": d.label,
                    "owned": d.owned,
                    "chunks": d.chunk_count,
                    "shared_roles": roles,
                }
            )
        return {"documents": listed}

    def delete_document(self, ctx: TrustedContext, arguments: Any) -> Payload:
        document_id = parse_arguments(DocumentRef, arguments).document_id
        if not self._registry.delete(ctx, document_id):
            raise _not_yours()
        # The registry already hides it; leftover vectors are never returned.
        with contextlib.suppress(QdrantError):
            self._vectors.delete_document(tenant_id=ctx.tenant_id, document_id=document_id)
        return {"document_id": document_id, "deleted": True}
