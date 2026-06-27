from __future__ import annotations

from sqlalchemy.orm import Session

from database import models
from vector.encoder import embed_texts
from vector.qdrant_client import DEFAULT_COLLECTION, upsert_vectors


def _chunks(text: str, max_chars: int = 3000) -> list[str]:
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    return [cleaned[idx : idx + max_chars] for idx in range(0, len(cleaned), max_chars)]


def index_document_version(db: Session, document_version_id: int, collection: str = DEFAULT_COLLECTION) -> int:
    version = db.query(models.DocumentVersion).filter_by(id=document_version_id).first()
    if not version:
        return 0
    document = version.document
    extracted = (
        db.query(models.ExtractedText)
        .filter(models.ExtractedText.document_version_id == document_version_id)
        .first()
    )
    if not extracted:
        return 0

    texts: list[str] = []
    payloads: list[dict] = []
    for idx, chunk in enumerate(_chunks("\n".join(part for part in (extracted.raw_text, extracted.ocr_text) if part))):
        texts.append(chunk)
        payloads.append(
            {
                "document_id": document.id,
                "document_version_id": version.id,
                "url": document.url,
                "document_type": document.document_type,
                "product_type": document.product_type,
                "score": 1.0,
                "snippet": chunk[:500],
                "kind": "document",
                "chunk": idx,
            }
        )

    clauses = db.query(models.Clause).filter_by(document_version_id=document_version_id).all()
    for idx, clause in enumerate(clauses):
        texts.append(clause.matched_text)
        payloads.append(
            {
                "document_id": document.id,
                "document_version_id": version.id,
                "url": document.url,
                "document_type": document.document_type,
                "product_type": document.product_type,
                "score": clause.confidence or 1.0,
                "snippet": clause.matched_text[:500],
                "kind": "clause",
                "clause_type": clause.clause_type,
            }
        )

    if document.product_type:
        texts.append(document.product_type)
        payloads.append(
            {
                "document_id": document.id,
                "document_version_id": version.id,
                "url": document.url,
                "document_type": document.document_type,
                "product_type": document.product_type,
                "score": document.product_confidence or 1.0,
                "snippet": document.product_type,
                "kind": "loan_product",
            }
        )

    if not texts:
        return 0
    vectors = embed_texts(texts)
    ids = [version.id * 100000 + idx for idx in range(1, len(texts) + 1)]
    upsert_vectors(collection, ids, [vector.tolist() for vector in vectors], payloads)
    return len(texts)
