"""Qdrant through its official REST API (no client library: it would add gRPC and numeric
dependencies for six calls). Loopback only, no redirects, API key from an owner-only file.

Qdrant is never the authority on access: every search is filtered by tenant *and* by the
document ids PostgreSQL says the caller may see, and the caller re-checks every hit.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx2

from pel_core import loopback

_LOOPBACK = re.compile(r"^http://127\.0\.0\.1:(\d{4,5})$")
_POINT_NAMESPACE = uuid.UUID("2f1c6a9e-5d0b-4c3e-9a7e-6b1d2c3f4a5b")
COLLECTION = "pel_documents"
DIMENSIONS = 768  # nomic-embed-text
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class QdrantError(Exception):
    """The vector store failed. Carries a fixed code only."""


@dataclass(frozen=True)
class VectorHit:
    document_id: str
    chunk: int
    text: str
    score: float


def point_id(document_id: str, chunk: int) -> str:
    return str(uuid.uuid5(_POINT_NAMESPACE, f"{document_id}:{chunk}"))


class QdrantStore:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "http://127.0.0.1:6333",
        collection: str = COLLECTION,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        if _LOOPBACK.fullmatch(base_url) is None:
            raise ValueError("the vector store is reached on loopback only")
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", collection):
            raise ValueError("invalid collection name")
        self._base = base_url
        self._key = api_key
        self._collection = collection
        self._transport = transport

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        try:
            with loopback.client(transport=self._transport, timeout=30.0) as http:
                response = http.request(
                    method, self._base + path, json=body, headers={"api-key": self._key}
                )
        except httpx2.HTTPError:
            raise QdrantError("unreachable") from None
        if response.status_code == 404:
            return None
        if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
            raise QdrantError("bad_response")
        try:
            return response.json().get("result")
        except (ValueError, AttributeError):
            raise QdrantError("bad_response") from None

    def ensure_collection(self) -> None:
        path = f"/collections/{self._collection}"
        if self._request("GET", path) is None:
            self._request("PUT", path, {"vectors": {"size": DIMENSIONS, "distance": "Cosine"}})
            for field in ("tenant_id", "document_id"):
                self._request(
                    "PUT",
                    f"{path}/index?wait=true",
                    {"field_name": field, "field_schema": "keyword"},
                )

    def upsert(
        self,
        *,
        tenant_id: str,
        document_id: str,
        chunks: Sequence[str],
        vectors: Sequence[Sequence[float]],
    ) -> None:
        if len(chunks) != len(vectors) or any(len(v) != DIMENSIONS for v in vectors):
            raise QdrantError("bad_vectors")
        points = [
            {
                "id": point_id(document_id, index),
                "vector": [float(x) for x in vector],
                "payload": {
                    "tenant_id": tenant_id,
                    "document_id": document_id,
                    "chunk": index,
                    "text": text,
                },
            }
            for index, (text, vector) in enumerate(zip(chunks, vectors, strict=True))
        ]
        self._request(
            "PUT", f"/collections/{self._collection}/points?wait=true", {"points": points}
        )

    def search(
        self,
        *,
        tenant_id: str,
        document_ids: Sequence[str],
        vector: Sequence[float],
        limit: int,
    ) -> list[VectorHit]:
        if not document_ids:
            return []
        body = {
            "query": [float(x) for x in vector],
            "filter": {
                "must": [
                    {"key": "tenant_id", "match": {"value": tenant_id}},
                    {"key": "document_id", "match": {"any": list(document_ids)}},
                ]
            },
            "limit": limit,
            "with_payload": True,
        }
        result = self._request("POST", f"/collections/{self._collection}/points/query", body)
        hits = []
        for point in (result or {}).get("points", []):
            payload = point.get("payload") or {}
            try:
                hits.append(
                    VectorHit(
                        document_id=str(payload["document_id"]),
                        chunk=int(payload["chunk"]),
                        text=str(payload["text"]),
                        score=float(point["score"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                raise QdrantError("bad_response") from None
            if payload.get("tenant_id") != tenant_id:
                raise QdrantError("filter_violated")
        return hits

    def texts(self, *, tenant_id: str, document_id: str, limit: int) -> list[str] | None:
        """The chunks of one document in order, for the keyword index of documents indexed before
        there was one (ADR-0055). None when they are not complete."""
        body = {
            "filter": {
                "must": [
                    {"key": "tenant_id", "match": {"value": tenant_id}},
                    {"key": "document_id", "match": {"value": document_id}},
                ]
            },
            "limit": limit,
            "with_payload": True,
            "with_vector": False,
        }
        result = self._request("POST", f"/collections/{self._collection}/points/scroll", body)
        found: dict[int, str] = {}
        for point in (result or {}).get("points", []):
            payload = point.get("payload") or {}
            if (payload.get("tenant_id"), payload.get("document_id")) != (tenant_id, document_id):
                raise QdrantError("filter_violated")
            try:
                found[int(payload["chunk"])] = str(payload["text"])
            except (KeyError, TypeError, ValueError):
                raise QdrantError("bad_response") from None
        if sorted(found) != list(range(limit)):
            return None
        return [found[n] for n in range(limit)]

    def delete_document(self, *, tenant_id: str, document_id: str) -> None:
        body = {
            "filter": {
                "must": [
                    {"key": "tenant_id", "match": {"value": tenant_id}},
                    {"key": "document_id", "match": {"value": document_id}},
                ]
            }
        }
        self._request("POST", f"/collections/{self._collection}/points/delete?wait=true", body)
