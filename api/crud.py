from __future__ import annotations

from typing import List, Optional

from sqlalchemy import or_, func
from sqlalchemy.orm import Session, joinedload

from crawler.config import load_registry
from crawler.utils import normalize_url
from database import models


# ── Legacy ↔ Intelligence risk-level compatibility (public API boundary only) ──
# The pipeline stores the richer Intelligence taxonomy (safe/low/medium/high/
# critical) in ``RiskAssessment.risk_level`` and the full breakdown in ``details``.
# The public API historically exposed the legacy 4-level taxonomy, so we translate
# *only* at the API boundary — the internal taxonomy stays untouched in the DB and
# in each row's ``details`` (which still carries the intelligence ``risk_level``).
_INTELLIGENCE_TO_LEGACY = {
    "safe": "SAFE", "low": "CAUTION", "medium": "RISKY", "high": "DANGEROUS", "critical": "DANGEROUS",
}
_LEGACY_TO_INTELLIGENCE = {
    "SAFE": ["safe"], "CAUTION": ["low"], "RISKY": ["medium"], "DANGEROUS": ["high", "critical"],
}


def to_legacy_risk_level(value):
    """Map an internal Intelligence risk level to the legacy public level. Values
    already in the legacy taxonomy (or unknown) pass through unchanged (idempotent)."""
    if value is None:
        return value
    return _INTELLIGENCE_TO_LEGACY.get(str(value).strip().lower(), value)


def risk_level_filter_candidates(value: str) -> list[str]:
    """Stored-value candidates for a ``risk_level`` query filter. A legacy value
    expands to the internal level(s) it represents (plus itself, for any legacy-era
    rows); an internal value matches as-is — so both vocabularies keep working."""
    key = str(value).strip().upper()
    if key in _LEGACY_TO_INTELLIGENCE:
        return _LEGACY_TO_INTELLIGENCE[key] + [value]
    return [value]


def seed_registry(db: Session) -> int:
    created = 0
    for institution_config in load_registry():
        existing = db.query(models.Institution).filter_by(domain=institution_config.domain).first()
        if existing:
            existing.name = institution_config.name
            existing.category = institution_config.category
            existing.institution_type = institution_config.institution_type
            existing.homepage_url = institution_config.homepage_url
            existing.crawl_priority = institution_config.crawl_priority
            existing.active = institution_config.active
            continue
        db.add(models.Institution(**institution_config.as_model_kwargs()))
        created += 1
    db.commit()
    return created


def list_institutions(db: Session, limit: int = 100, category: str | None = None) -> List[models.Institution]:
    query = db.query(models.Institution).order_by(models.Institution.crawl_priority.desc(), models.Institution.name.asc())
    if category:
        query = query.filter(models.Institution.category == category)
    return query.limit(limit).all()


def list_documents(
    db: Session,
    limit: int = 100,
    document_type: str | None = None,
    product_type: str | None = None,
    institution_id: int | None = None,
):
    query = db.query(models.Document).order_by(models.Document.updated_at.desc())
    if document_type:
        query = query.filter(models.Document.document_type == document_type)
    if product_type:
        query = query.filter(models.Document.product_type == product_type)
    if institution_id:
        query = query.filter(models.Document.institution_id == institution_id)
    return query.limit(limit).all()


def get_document(db: Session, document_id: int):
    return (
        db.query(models.Document)
        .options(joinedload(models.Document.versions))
        .filter_by(id=document_id)
        .first()
    )


def list_clauses(db: Session, limit: int = 100, clause_type: str | None = None):
    query = db.query(models.Clause).order_by(models.Clause.confidence.desc().nullslast())
    if clause_type:
        query = query.filter(models.Clause.clause_type == clause_type)
    return query.limit(limit).all()


def list_risks(db: Session, limit: int = 100, risk_level: str | None = None):
    query = db.query(models.RiskAssessment).order_by(models.RiskAssessment.score.desc().nullslast())
    if risk_level:
        # Accept both legacy and intelligence filter values (backward compatible).
        query = query.filter(models.RiskAssessment.risk_level.in_(risk_level_filter_candidates(risk_level)))
    return query.limit(limit).all()


def create_crawl_job(
    db: Session,
    start_url: str | None,
    institution_id: Optional[int] = None,
    request: dict | None = None,
):
    crawl_job = models.CrawlJob(
        institution_id=institution_id,
        start_url=normalize_url(start_url) if start_url else None,
        status="pending",
        request=request or {},
    )
    db.add(crawl_job)
    db.commit()
    db.refresh(crawl_job)
    return crawl_job


def text_search(db: Session, query_text: str, limit: int = 20):
    pattern = f"%{query_text}%"
    rows = (
        db.query(models.Document, models.DocumentVersion, models.ExtractedText)
        .join(models.DocumentVersion, models.DocumentVersion.document_id == models.Document.id)
        .join(models.ExtractedText, models.ExtractedText.document_version_id == models.DocumentVersion.id)
        .filter(or_(models.ExtractedText.raw_text.ilike(pattern), models.ExtractedText.ocr_text.ilike(pattern)))
        .limit(limit)
        .all()
    )

    results = []
    query_lower = query_text.lower()
    for document, version, extracted in rows:
        body = extracted.raw_text or extracted.ocr_text or ""
        lower = body.lower()
        idx = lower.find(query_lower)
        if idx < 0:
            idx = 0
        snippet = body[max(0, idx - 160) : idx + 360].replace("\n", " ").strip()
        results.append(
            {
                "document_id": document.id,
                "document_version_id": version.id,
                "url": document.url,
                "document_type": document.document_type,
                "product_type": document.product_type,
                "score": 0.5,
                "snippet": snippet,
            }
        )
    return results


def list_financial_fields(
    db: Session,
    limit: int = 100,
    document_version_id: int | None = None,
    document_id: int | None = None,
    institution_id: int | None = None,
    field_name: str | None = None,
):
    query = db.query(models.FinancialField).order_by(models.FinancialField.created_at.desc())
    if document_version_id:
        query = query.filter(models.FinancialField.document_version_id == document_version_id)
    if document_id:
        query = query.join(models.DocumentVersion).filter(models.DocumentVersion.document_id == document_id)
    if institution_id:
        query = query.join(models.DocumentVersion).join(models.Document).filter(models.Document.institution_id == institution_id)
    if field_name:
        query = query.filter(models.FinancialField.field_name == field_name)
    return query.limit(limit).all()


def get_latest_risk_for_document(db: Session, document_id: int):
    return (
        db.query(models.RiskAssessment)
        .join(models.DocumentVersion)
        .filter(models.DocumentVersion.document_id == document_id)
        .order_by(models.RiskAssessment.created_at.desc())
        .first()
    )


def get_latest_graph_for_document(db: Session, document_id: int):
    """Most recent persisted Knowledge Graph for any version of a document."""
    return (
        db.query(models.KnowledgeGraph)
        .join(models.DocumentVersion)
        .filter(models.DocumentVersion.document_id == document_id)
        .order_by(models.KnowledgeGraph.created_at.desc())
        .first()
    )


def institution_coverage(db: Session, limit: int = 100):
    # returns basic coverage per institution: document counts and last crawl job
    rows = (
        db.query(models.Institution.id, models.Institution.name, func.count(models.Document.id).label("documents_count"))
        .outerjoin(models.Document)
        .group_by(models.Institution.id)
        .limit(limit)
        .all()
    )
    results = []
    for inst_id, name, doc_count in rows:
        last_job = (
            db.query(models.CrawlJob)
            .filter(models.CrawlJob.institution_id == inst_id)
            .order_by(models.CrawlJob.started_at.desc())
            .first()
        )
        results.append({
            "institution_id": inst_id,
            "name": name,
            "documents_count": int(doc_count or 0),
            "last_crawl_at": last_job.started_at if last_job else None,
        })
    return results


def get_crawl_stats(db: Session):
    total = int(db.query(func.count(models.CrawlJob.id)).scalar() or 0)
    pending = int(db.query(func.count(models.CrawlJob.id)).filter(models.CrawlJob.status == "pending").scalar() or 0)
    running = int(db.query(func.count(models.CrawlJob.id)).filter(models.CrawlJob.status == "running").scalar() or 0)
    success = int(db.query(func.count(models.CrawlJob.id)).filter(models.CrawlJob.status == "completed").scalar() or 0)
    failed = int(db.query(func.count(models.CrawlJob.id)).filter(models.CrawlJob.status == "failed").scalar() or 0)
    avg_pages = db.query(func.avg(models.CrawlJob.pages_crawled)).scalar()
    return {
        "total_jobs": total,
        "pending": pending,
        "running": running,
        "success": success,
        "failed": failed,
        "avg_pages_crawled": float(avg_pages) if avg_pages is not None else None,
    }
