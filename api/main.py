from __future__ import annotations

import hmac
import os
import subprocess
import sys
from pathlib import Path
from typing import List

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from api import crud, schemas
from database.session import SessionLocal, get_db, init_db
from monitoring import metrics_response
from fastapi.responses import JSONResponse, Response

PROJECT_ROOT = Path(__file__).resolve().parents[1]

app = FastAPI(
    title="Loan Document Intelligence API",
    description="Crawler, extraction, clause, risk, and search API for Indian loan disclosure documents.",
    version="2.0.0",
)


@app.on_event("startup")
def startup_event():
    init_db()
    db = SessionLocal()
    try:
        crud.seed_registry(db)
    finally:
        db.close()


@app.get("/health")
def health():
    # basic health check; verify DB connectivity
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        return {"status": "ok", "service": "loan-document-intelligence"}
    except Exception as exc:
        return {"status": "error", "service": "loan-document-intelligence", "error": str(exc)}


@app.get("/health/live")
def liveness():
    """Liveness probe — the process is up and serving. Intentionally checks no
    external dependency, so an orchestrator restarts the container only when the
    app itself is wedged (not when a backing service is briefly unavailable)."""
    return {"status": "alive", "service": "loan-document-intelligence"}


@app.get("/health/ready")
def readiness():
    """Readiness probe — the service can serve traffic. Gates on the database
    (required); Qdrant is reported best-effort but does not fail readiness because
    semantic search degrades gracefully to SQL search. Returns 503 when not ready so
    load balancers / orchestrators hold traffic."""
    checks: dict = {}
    ready = True
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {exc}"
        ready = False
    try:
        from vector.qdrant_client import _client

        _client().get_collections()
        checks["qdrant"] = "ok"
    except Exception as exc:
        checks["qdrant"] = f"unavailable: {exc}"  # non-fatal (search degrades to SQL)

    payload = {"status": "ready" if ready else "not_ready", "checks": checks}
    return payload if ready else JSONResponse(status_code=503, content=payload)


def _crawler_command(request: schemas.CrawlRequest) -> list[str]:
    command = [sys.executable, "main.py", "--max-pages", str(request.max_pages)]
    if request.start_url:
        command.extend(["--start-url", request.start_url])
    elif request.category:
        command.extend(["--category", request.category])
    return command


def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    """Optional API-key gate for mutating endpoints.

    Configuration-driven and read at request time:
    * ``API_KEY`` unset/empty → authentication is disabled (development behavior
      preserved unchanged).
    * ``API_KEY`` set → the request must present a matching ``X-API-Key`` header,
      otherwise ``401``. Compared in constant time to avoid timing leaks.
    """
    configured = os.getenv("API_KEY")
    if not configured:
        return
    if not x_api_key or not hmac.compare_digest(x_api_key, configured):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


@app.post("/crawl", response_model=schemas.CrawlJobOut)
def trigger_crawl(
    request: schemas.CrawlRequest,
    db: Session = Depends(get_db),
    _auth: None = Depends(require_api_key),
):
    payload = request.model_dump() if hasattr(request, "model_dump") else request.dict()
    crawl_job = crud.create_crawl_job(db, start_url=request.start_url, request=payload)
    command = _crawler_command(request)
    if request.background:
        subprocess.Popen(command, cwd=PROJECT_ROOT)
    else:
        subprocess.run(command, cwd=PROJECT_ROOT, check=False)
    return crawl_job


@app.get("/institutions", response_model=List[schemas.InstitutionOut])
def list_institutions(
    limit: int = Query(default=100, ge=1, le=1000),
    category: str | None = None,
    db: Session = Depends(get_db),
):
    return crud.list_institutions(db, limit=limit, category=category)


@app.get("/financial_fields", response_model=List[schemas.FinancialFieldOut])
def list_financial_fields(
    limit: int = Query(default=100, ge=1, le=1000),
    document_version_id: int | None = None,
    document_id: int | None = None,
    institution_id: int | None = None,
    field_name: str | None = None,
    db: Session = Depends(get_db),
):
    return crud.list_financial_fields(
        db,
        limit=limit,
        document_version_id=document_version_id,
        document_id=document_id,
        institution_id=institution_id,
        field_name=field_name,
    )


@app.get("/documents/{id}/alerts", response_model=schemas.AlertsOut)
def document_alerts(id: int, db: Session = Depends(get_db)):
    risk = crud.get_latest_risk_for_document(db, id)
    if not risk:
        return {"borrower_alerts": [], "warnings": [], "risk_level": "SAFE", "overall_risk_score": 0.0}
    details = risk.details or {}
    return {
        "borrower_alerts": details.get("borrower_alerts", []),
        "warnings": details.get("warnings", []),
        # Legacy taxonomy at the public boundary; the intelligence level stays in details.
        "risk_level": crud.to_legacy_risk_level(
            details.get("risk_level") or details.get("level") or risk.risk_level
        ),
        "overall_risk_score": details.get("overall_risk_score") or details.get("score") or (risk.score or 0.0),
    }


@app.get("/coverage/institutions", response_model=List[schemas.InstitutionCoverageOut])
def coverage_institutions(limit: int = Query(default=100, ge=1, le=1000), db: Session = Depends(get_db)):
    return crud.institution_coverage(db, limit=limit)


@app.get("/dashboard/crawl_stats", response_model=schemas.CrawlStatsOut)
def dashboard_crawl_stats(db: Session = Depends(get_db)):
    stats = crud.get_crawl_stats(db)
    return stats


@app.get("/metrics")
def metrics():
    payload, content_type = metrics_response()
    return Response(content=payload, media_type=content_type)


@app.get("/documents", response_model=List[schemas.DocumentOut])
def list_documents(
    limit: int = Query(default=100, ge=1, le=1000),
    document_type: str | None = None,
    product_type: str | None = None,
    institution_id: int | None = None,
    db: Session = Depends(get_db),
):
    return crud.list_documents(
        db,
        limit=limit,
        document_type=document_type,
        product_type=product_type,
        institution_id=institution_id,
    )


@app.get("/documents/{id}", response_model=schemas.DocumentDetailOut)
def get_document(id: int, db: Session = Depends(get_db)):
    document = crud.get_document(db, document_id=id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    return document


@app.get("/documents/{id}/graph")
def document_graph(id: int, db: Session = Depends(get_db)):
    """Latest persisted Knowledge Graph for a document (Phase 10 integration).

    Additive endpoint — returns the serialized GraphDocument and summary counts, or
    404 if the document has not been processed through the intelligence pipeline yet.
    """
    kg = crud.get_latest_graph_for_document(db, id)
    if not kg:
        raise HTTPException(status_code=404, detail="Knowledge graph not found")
    return {
        "document_id": id,
        "document_version_id": kg.document_version_id,
        "node_count": kg.node_count,
        "relationship_count": kg.relationship_count,
        "schema_version": kg.schema_version,
        "graph": kg.graph,
    }


@app.get("/clauses", response_model=List[schemas.ClauseOut])
def list_clauses(
    limit: int = Query(default=100, ge=1, le=1000),
    clause_type: str | None = None,
    db: Session = Depends(get_db),
):
    return crud.list_clauses(db, limit=limit, clause_type=clause_type)


@app.get("/risks", response_model=List[schemas.RiskOut])
def list_risks(
    limit: int = Query(default=100, ge=1, le=1000),
    risk_level: str | None = None,
    db: Session = Depends(get_db),
):
    rows = crud.list_risks(db, limit=limit, risk_level=risk_level)
    # Expose the legacy risk levels at the public boundary; the richer Intelligence
    # taxonomy is preserved unchanged in each row's ``details`` (incl. its own
    # ``risk_level``, ``risks``, ``summary``, ``validations``).
    return [
        {
            "id": r.id,
            "document_version_id": r.document_version_id,
            "risk_level": crud.to_legacy_risk_level(r.risk_level),
            "score": r.score,
            "rationale": r.rationale,
            "details": r.details,
        }
        for r in rows
    ]


@app.get("/search", response_model=List[schemas.SearchResult])
def search(q: str, limit: int = Query(default=20, ge=1, le=100), db: Session = Depends(get_db)):
    try:
        from vector.qdrant_client import semantic_search

        semantic_results = semantic_search(q, limit=limit)
        if semantic_results:
            return semantic_results
    except Exception:
        pass
    return crud.text_search(db, q, limit=limit)
