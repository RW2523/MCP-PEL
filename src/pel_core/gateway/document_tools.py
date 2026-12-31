"""Handlers for the document capabilities (P5.3), collections, summaries and comparisons (ADR-0054,
ADR-0056) and the knowledge graph (W3, ADR-0037). Long work (embedding, search, answers, summaries,
graph builds) runs as jobs; listing, collections, graph queries and deletion are direct.
Ownership and sharing come from the registry, at every call."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Collection
from datetime import timedelta
from typing import Annotated, Any, Literal, cast

from pydantic import Field, JsonValue

from pel_core.artifacts import ArtifactRefused, ArtifactStore, Label, QuotaExceeded
from pel_core.document_collections import (
    CollectionRefused,
    CollectionStore,
    DocumentCollection,
)
from pel_core.documents import EXCERPT_LABELS, DocumentRegistry
from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools, _not_yours
from pel_core.guard import parse_arguments
from pel_core.jobs.knowledge import contradiction, statement
from pel_core.jobs.reading import MAX_COMPARED, MAX_SUMMARIZED
from pel_core.knowledge import GraphStore, contradictions
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.vector import QdrantError, QdrantStore

Payload = dict[str, JsonValue]
Role = Literal["financial_analyst", "employee", "hr_admin"]


class IndexRequest(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]
    share_with_roles: Annotated[list[Role], Field(max_length=3)] = Field(default_factory=list)
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


CollectionId = Annotated[str, Field(pattern=r"^col-[0-9a-f]{32}$")]
DocumentId = Annotated[str, Field(pattern=r"^doc-[0-9a-f]{32}$")]
DocumentIds = Annotated[list[DocumentId], Field(max_length=200)]
Name = Annotated[str, Field(min_length=1, max_length=80)]
Search = Literal["auto", "keyword", "vector", "graph", "hybrid"]


class SearchRequest(Contract):
    query: Annotated[str, Field(min_length=1, max_length=500)]
    top_k: Annotated[int, Field(ge=1, le=10)] = 5
    strategy: Search = "auto"
    collection_id: CollectionId | None = None
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class AnswerRequest(Contract):
    question: Annotated[str, Field(min_length=1, max_length=500)]
    strategy: Search = "auto"
    collection_id: CollectionId | None = None
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class DocumentRef(Contract):
    document_id: Annotated[str, Field(pattern=r"^doc-[0-9a-f]{32}$")]


def _name(given: str) -> str:
    """One line, single spaces, no control characters; never empty."""
    name = " ".join("".join(c if c.isprintable() else " " for c in given).split())
    if not name:
        raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
    return name


def _refused(refused: CollectionRefused) -> PelError:
    if str(refused) == "name_taken":
        return PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
    return PelError(ErrorCode.QUOTA_EXCEEDED, ReasonCode.QUOTA_EXCEEDED)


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
    collection_id: CollectionId | None = None
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class NewCollection(Contract):
    name: Name
    document_ids: DocumentIds = Field(default_factory=list)


class CollectionChange(Contract):
    collection_id: CollectionId
    name: Name | None = None
    add_document_ids: DocumentIds = Field(default_factory=list)
    remove_document_ids: DocumentIds = Field(default_factory=list)


class CollectionRef(Contract):
    collection_id: CollectionId


class ReadingRequest(Contract):
    """Documents by id, or one collection; never both."""

    document_ids: Annotated[list[DocumentId], Field(max_length=MAX_SUMMARIZED)] | None = None
    collection_id: CollectionId | None = None
    about: Annotated[str, Field(min_length=1, max_length=300)] | None = None
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 0


class DocumentTools:
    def __init__(
        self, jobs: JobTools, registry: DocumentRegistry, vectors: QdrantStore,
        collections: CollectionStore, graphs: GraphStore | None = None,
        artifacts: ArtifactStore | None = None,
    ) -> None:  # fmt: skip
        self._jobs = jobs
        self._registry = registry
        self._vectors = vectors
        self._collections = collections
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
            ctx, "search_documents",
            {"query": request.query, "top_k": request.top_k, "strategy": request.strategy,
             **self._within(ctx, request.collection_id)},
            request.wait_seconds,
        )  # fmt: skip

    def answer_from_documents(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(AnswerRequest, arguments, max_bytes=4_000)
        return self._jobs.submit_job(
            ctx, "answer_from_documents",
            {"question": request.question, "strategy": request.strategy,
             **self._within(ctx, request.collection_id)},
            request.wait_seconds,
        )  # fmt: skip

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

    # --- collections (ADR-0054) ---------------------------------------------------------------

    def _within(self, ctx: TrustedContext, collection_id: str | None) -> dict[str, JsonValue]:
        """The job argument for a collection, after a check that it is the caller's own. The job
        looks it up again when it runs."""
        if collection_id is None:
            return {}
        if self._collections.get(ctx, collection_id) is None:
            raise _not_yours()
        return {"collection_id": collection_id}

    def _shown(self, ctx: TrustedContext, group: DocumentCollection,
               visible: Collection[str]) -> Payload:  # fmt: skip
        """A collection as its owner may see it now: ids of documents they may see, and only the
        number of the others."""
        seen = [d for d in group.members if d in visible]
        return {
            "collection_id": group.id, "name": group.name, "document_ids": list[JsonValue](seen),
            "unavailable": len(group.members) - len(seen),
            "updated_at": group.updated_at.isoformat().replace("+00:00", "Z"),
        }  # fmt: skip

    def _one(self, ctx: TrustedContext, collection_id: str) -> Payload:
        group = self._collections.get(ctx, collection_id)
        if group is None:
            raise _not_yours()
        return self._shown(ctx, group, self._registry.visible(ctx))

    def _all_visible(self, ctx: TrustedContext, document_ids: list[str]) -> None:
        """Only documents the person may see can be added; any other looks like none."""
        if document_ids and not set(document_ids) <= set(self._registry.visible(ctx)):
            raise _not_yours()

    def create_collection(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(NewCollection, arguments)
        self._all_visible(ctx, request.document_ids)
        try:
            made = self._collections.create(ctx, _name(request.name), request.document_ids)
        except CollectionRefused as refused:
            raise _refused(refused) from None
        return self._one(ctx, made)

    def update_collection(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(CollectionChange, arguments, max_bytes=20_000)
        self._all_visible(ctx, request.add_document_ids)
        try:
            found = self._collections.change(
                ctx, request.collection_id,
                name=None if request.name is None else _name(request.name),
                add=request.add_document_ids, remove=request.remove_document_ids,
            )  # fmt: skip
        except CollectionRefused as refused:
            raise _refused(refused) from None
        if not found:
            raise _not_yours()
        return self._one(ctx, request.collection_id)

    def list_collections(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(NoArguments, arguments)
        visible = self._registry.visible(ctx)
        groups = self._collections.mine(ctx)
        return {"collections": list[JsonValue](self._shown(ctx, g, visible) for g in groups)}

    def delete_collection(self, ctx: TrustedContext, arguments: Any) -> Payload:
        collection_id = parse_arguments(CollectionRef, arguments).collection_id
        if not self._collections.delete(ctx, collection_id):
            raise _not_yours()
        return {"collection_id": collection_id, "deleted": True}

    # --- summaries and comparisons (ADR-0056) -------------------------------------------------

    def _read(self, ctx: TrustedContext, capability: str, arguments: Any, least: int,
              most: int) -> Payload:  # fmt: skip
        request = parse_arguments(ReadingRequest, arguments, max_bytes=4_000)
        ids = request.document_ids
        if (ids is None) is (request.collection_id is None):
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        which: dict[str, JsonValue]
        if ids is not None:
            if len(set(ids)) != len(ids) or not least <= len(ids) <= most:
                raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
            self._all_visible(ctx, ids)
            which = {"document_ids": list[JsonValue](ids)}
        else:
            which = self._within(ctx, request.collection_id)
        about: dict[str, JsonValue] = {} if request.about is None else {"about": request.about}
        return self._jobs.submit_job(ctx, capability, {**which, **about}, request.wait_seconds)

    def summarize_documents(self, ctx: TrustedContext, arguments: Any) -> Payload:
        return self._read(ctx, "summarize_documents", arguments, 1, MAX_SUMMARIZED)

    def compare_documents(self, ctx: TrustedContext, arguments: Any) -> Payload:
        return self._read(ctx, "compare_documents", arguments, 2, MAX_COMPARED)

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
            ctx, "answer_from_graph",
            {"question": request.question, **self._within(ctx, request.collection_id)},
            request.wait_seconds,
        )  # fmt: skip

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

    def delete_knowledge_graph(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """The graph only; its document stays searchable. Only the document's owner."""
        document_id = parse_arguments(DocumentRef, arguments).document_id
        if self._graphs is None:
            raise PelError(ErrorCode.NOT_INSTALLED, ReasonCode.NO_MATCHING_POLICY)
        document = self._registry.visible(ctx).get(document_id)
        if document is None or not document.owned:
            raise _not_yours()
        if document_id not in self._graphs.graphs(ctx.tenant_id, [document_id]):
            raise _not_yours()
        self._graphs.delete(document_id)
        return {"document_id": document_id, "deleted": True}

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
