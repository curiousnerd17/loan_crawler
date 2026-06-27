from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

import pydantic
from pydantic import BaseModel, Field

PYDANTIC_V2 = int(pydantic.VERSION.split(".", maxsplit=1)[0]) >= 2
if PYDANTIC_V2:
    from pydantic import ConfigDict
else:  # pragma: no cover - used only with Pydantic v1.
    ConfigDict = None


class OrmModel(BaseModel):
    if PYDANTIC_V2:
        model_config = ConfigDict(from_attributes=True)
    else:  # pragma: no cover - used only with Pydantic v1.
        class Config:
            orm_mode = True


class CrawlRequest(BaseModel):
    start_url: Optional[str] = None
    category: Optional[str] = None
    max_pages: int = Field(default=250, ge=1, le=5000)
    background: bool = True


class CrawlJobOut(OrmModel):
    id: int
    institution_id: Optional[int]
    start_url: Optional[str]
    status: str
    pages_crawled: int
    documents_found: int
    started_at: datetime
    finished_at: Optional[datetime]


class InstitutionOut(OrmModel):
    id: int
    name: str
    category: str
    institution_type: str
    domain: str
    homepage_url: str
    active: bool
    crawl_priority: int


class DocumentVersionOut(OrmModel):
    id: int
    document_id: int
    sha256: str
    fingerprint: Optional[str]
    duplicate_of_version_id: Optional[int]
    version_number: int
    file_path: str
    file_size: Optional[int]
    page_count: Optional[int]
    mime_type: Optional[str]
    is_current: bool
    extracted: bool
    ocr_performed: bool
    created_at: datetime


class DocumentOut(OrmModel):
    id: int
    institution_id: Optional[int]
    url: str
    normalized_url: str
    source_page_url: Optional[str]
    document_type: Optional[str]
    document_type_confidence: Optional[float]
    product_type: Optional[str]
    product_confidence: Optional[float]
    status: str
    downloaded: bool
    current_version_id: Optional[int]
    created_at: datetime


class DocumentDetailOut(DocumentOut):
    versions: list[DocumentVersionOut] = Field(default_factory=list)


class ClauseOut(OrmModel):
    id: int
    document_version_id: int
    clause_type: str
    matched_text: str
    confidence: Optional[float]
    page_number: Optional[int]
    extras: Optional[dict[str, Any]]


class RiskOut(OrmModel):
    id: int
    document_version_id: int
    risk_level: str
    score: Optional[float]
    rationale: Optional[str]
    details: Optional[dict[str, Any]]


class FinancialFieldOut(OrmModel):
    id: int
    document_version_id: int
    field_name: str
    value: Optional[float]
    unit: Optional[str]
    confidence: Optional[float]
    matched_text: Optional[str]
    page_number: Optional[int]
    extras: Optional[dict[str, Any]]


class InstitutionCoverageOut(BaseModel):
    institution_id: int
    name: str
    documents_count: int
    last_crawl_at: Optional[datetime]


class CrawlStatsOut(BaseModel):
    total_jobs: int
    pending: int
    running: int
    success: int
    failed: int
    avg_pages_crawled: Optional[float]


class AlertsOut(BaseModel):
    borrower_alerts: list[str]
    warnings: list[str]
    risk_level: str
    overall_risk_score: float


class SearchResult(BaseModel):
    document_id: int
    document_version_id: int
    url: str
    document_type: Optional[str]
    product_type: Optional[str]
    score: float
    snippet: str
