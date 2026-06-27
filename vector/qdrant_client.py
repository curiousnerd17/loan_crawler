from __future__ import annotations

import os
from typing import List

try:
    from qdrant_client import QdrantClient
    from qdrant_client.http.models import Distance, PointStruct, VectorParams
except Exception:  # pragma: no cover - optional service dependency.
    QdrantClient = None
    Distance = None
    PointStruct = None
    VectorParams = None

from vector.encoder import embed_texts

DEFAULT_COLLECTION = os.getenv("QDRANT_COLLECTION", "loan_documents")
QDRANT_HOST = os.getenv("QDRANT_HOST", "localhost")
QDRANT_PORT = int(os.getenv("QDRANT_PORT", "6333"))


def _client():
    if QdrantClient is None:
        raise RuntimeError("qdrant-client package not installed")
    return QdrantClient(host=QDRANT_HOST, port=QDRANT_PORT)


def ensure_collection(collection: str = DEFAULT_COLLECTION, vector_size: int = 384) -> None:
    client = _client()
    existing = {row.name for row in client.get_collections().collections}
    if collection in existing:
        return
    client.create_collection(
        collection_name=collection,
        vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
    )


def upsert_vectors(
    collection: str,
    ids: List[int | str],
    vectors: List[List[float]],
    payloads: List[dict] | None = None,
) -> None:
    ensure_collection(collection=collection, vector_size=len(vectors[0]) if vectors else 384)
    client = _client()
    payloads = payloads or [{} for _ in ids]
    points = [
        PointStruct(id=point_id, vector=vector, payload=payload)
        for point_id, vector, payload in zip(ids, vectors, payloads)
    ]
    client.upsert(collection_name=collection, points=points)


def semantic_search(query: str, collection: str = DEFAULT_COLLECTION, limit: int = 10) -> list[dict]:
    vector = embed_texts([query])[0].tolist()
    client = _client()
    hits = client.search(collection_name=collection, query_vector=vector, limit=limit)
    results = []
    for hit in hits:
        payload = hit.payload or {}
        payload["score"] = float(hit.score)
        results.append(payload)
    return results
