"""Handlers for the document capabilities (P5.3) and the knowledge graph (W3, ADR-0037). Long
work (embedding, search, answers, graph builds) runs as jobs; listing, graph queries and deletion
are direct. Ownership and sharing come from the registry, at every call."""

from __future__ import annotations

import contextlib
import json
from datetime import timedelta
from typing import Annotated, Any, Literal, cast

from pydantic import Field, JsonValue

from pel_core.artifacts import ArtifactRefused, ArtifactStore, Label, QuotaExceeded
from pel_core.documents import EXCERPT_LABELS, DocumentRegistry
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools, _not_yours
from pel_core.guard import parse_arguments
from pel_core.jobs.knowledge import contradiction, statement
from pel_core.knowledge import GraphStore, contradictions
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


class BuildGraphRequest(Contract):
    document_id: Annotated[str, Field(pattern=r"^doc-[0-9a-f]{32}$")]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 0


class GraphQuery(Contract):
    entity: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    depth: Annotated[int, Field(ge=1, le=2)] = 1


class ExportGraphRequest(Contract):
    document_id: Annotated[str, Field(pattern=r"^doc-[0-9a-f]{32}$")]
    ttl_days: Annotated[int, Field(ge=1, le=30)] = 7


class GraphQuestion(Contract):
    question: Annotated[str, Field(min_length=1, max_length=500)]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class DocumentTools:
    def __init__(
        self, jobs: JobTools, registry: DocumentRegistry, vectors: QdrantStore,
        graphs: GraphStore | None = None, artifacts: ArtifactStore | None = None,
    ) -> None:  # fmt: skip
        self._jobs = jobs
        self._registry = registry
        self._vectors = vectors
        self._graphs = graphs
        self._artifacts = artifacts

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
        # Newest first (W3): sorted by id, a person with more than 200 documents never saw new ones.
        newest = sorted(self._registry.visible(ctx).values(),
                        key=lambda d: (d.created_at.timestamp() if d.created_at else 0.0, d.id),
                        reverse=True)  # fmt: skip
        for d in newest[:200]:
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
        if self._graphs is not None:  # its knowledge graph goes with it (W3)
            self._graphs.delete(document_id)
        return {"document_id": document_id, "deleted": True}

    # --- knowledge graph (W3, ADR-0037) ------------------------------------------------------

    def build_knowledge_graph(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(BuildGraphRequest, arguments)
        found = self._registry.visible(ctx).get(request.document_id)
        if found is None or not found.owned:  # someone else's document looks like none
            raise _not_yours()
        return self._jobs.submit_job(
            ctx, "build_knowledge_graph", {"document_id": request.document_id},
            request.wait_seconds,
        )  # fmt: skip

    def answer_from_graph(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(GraphQuestion, arguments, max_bytes=4_000)
        return self._jobs.submit_job(
            ctx, "answer_from_graph", {"question": request.question}, request.wait_seconds
        )

    def query_knowledge_graph(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(GraphQuery, arguments, max_bytes=2_000)
        if self._graphs is None:
            raise PelError(ErrorCode.NOT_INSTALLED, ReasonCode.NO_MATCHING_POLICY)
        visible = sorted(d.id for d in self._registry.visible(ctx).values()
                         if d.label in EXCERPT_LABELS)  # fmt: skip
        graphs = self._graphs.graphs(ctx.tenant_id, visible)
        found = self._graphs.neighbourhood(ctx.tenant_id, sorted(graphs), request.entity,
                                           request.depth)  # fmt: skip
        disputed, disputed_cut = self._graphs.contradictions(ctx.tenant_id, sorted(graphs),
                                                             found.keys)  # fmt: skip
        return {
            "graphs": [
                {"document_id": g.document_id, "entities": g.entities, "relations": g.relations,
                 "chunks_read": g.chunks_read, "chunks_total": g.chunks_total,
                 "outdated": g.outdated}
                for g in sorted(graphs.values(), key=lambda g: g.document_id)[:200]
            ],
            "entities": [
                {"name": e.name, "kind": e.kind, "mentions": e.mentions,
                 "documents": list[JsonValue](e.documents[:200])}
                for e in found.entities
            ],
            "relations": [
                {"subject": r.subject, "predicate": r.predicate, "object": r.object,
                 "document_id": r.document_id, "chunk": r.chunk, "evidence": r.evidence}
                for r in found.relations
            ],
            "contradictions": [contradiction(c) for c in disputed],
            "truncated": {"graphs": len(graphs) > 200, "entities": found.entities_cut,
                          "relations": found.relations_cut, "contradictions": disputed_cut},
        }  # fmt: skip

    def export_knowledge_graph(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """The owner's copy of one graph, as a private file (ADR-0046). Only the document's owner:
        a copy would outlive the sharing that let someone else read it."""
        request = parse_arguments(ExportGraphRequest, arguments)
        if self._graphs is None or self._artifacts is None:
            raise PelError(ErrorCode.NOT_INSTALLED, ReasonCode.NO_MATCHING_POLICY)
        document = self._registry.visible(ctx).get(request.document_id)
        if document is None or not document.owned or document.label not in EXCERPT_LABELS:
            raise _not_yours()
        graph = self._graphs.graphs(ctx.tenant_id, [document.id]).get(document.id)
        if graph is None or graph.outdated:  # none yet, or built before relations had evidence
            raise PelError(ErrorCode.RESULT_EXPIRED, ReasonCode.RESULT_UNAVAILABLE)
        entities, relations = self._graphs.whole(ctx.tenant_id, document.id)
        found = contradictions(relations)
        body = {
            "format": "mcp-pel-knowledge-graph", "version": 1, "document_id": document.id,
            "label": document.label, "built_at": graph.built_at.isoformat(),
            "model": graph.model, "chunks_read": graph.chunks_read,
            "chunks_total": graph.chunks_total, "dropped": graph.dropped,
            "entities": [{"name": e.name, "kind": e.kind, "mentions": e.mentions}
                         for e in entities],
            "relations": [statement(r) for r in relations],
            "possible_contradictions": [contradiction(c) for c in found],
        }  # fmt: skip
        data = json.dumps(body, ensure_ascii=False, indent=1).encode()
        try:
            record = self._artifacts.put(
                ctx,
                data,
                media_type="application/json",
                label=cast("Label", document.label),
                ttl=timedelta(days=request.ttl_days),
            )
        except QuotaExceeded:
            raise PelError(ErrorCode.QUOTA_EXCEEDED, ReasonCode.QUOTA_EXCEEDED) from None
        except ArtifactRefused:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT) from None
        denied = sum(1 for r in relations if r.denied)
        return {
            "artifact_id": record.id, "document_id": document.id, "entities": len(entities),
            "relations": len(relations) - denied, "denied": denied, "contradictions": len(found),
            "size_bytes": record.size_bytes, "label": record.label,
            "expires_at": record.expires_at.isoformat().replace("+00:00", "Z"),
        }  # fmt: skip
