from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict

from sqlalchemy import func
from sqlalchemy.orm import Session

from crawler.analytics import CrawlAnalytics
from crawler.clauses.engine import extract_clauses
from crawler.classifier import classify_document, classify_primary_product
from crawler.config import registry_by_domain
from crawler.document_detector import detect_document_with_confidence
from crawler.downloader import download_file
from crawler.extractor import extract_pdf
from crawler.fingerprint import file_sha256, text_fingerprint
from crawler.language_detection import detect_language
from crawler.mime_utils import verify_mime
from crawler.ocr import ocr_pdf
from crawler.risk.engine import assess_risk
from crawler.financial.engine import FinancialExtractor
from crawler.structured_logging import log_event
from crawler.utils import get_domain, normalize_url
from database import models
from database import session as db_session
import time

from monitoring import (
    record_document_processed,
    record_crawl_failure,
    record_ocr_failure,
    record_extraction_failure,
    record_extraction_count,
    observe_processing_latency,
    set_institutions_count,
    set_coverage_metrics,
)

RAW_DIR = Path("storage/raw")
RAW_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)


class DocumentPipeline:
    """Download, version, extract, classify, and persist discovered loan documents."""

    def open_spider(self, spider):
        self.db: Session = db_session.SessionLocal()
        self.registry = registry_by_domain()
        # Capture analytics accumulator created by DiscoverySpider (or subclasses).
        # Falls back to a fresh instance so the pipeline works with any spider.
        self.analytics: CrawlAnalytics = getattr(
            spider, "analytics", CrawlAnalytics()
        )
        try:
            count = int(self.db.query(func.count(models.Institution.id)).scalar() or 0)
            set_institutions_count(count)
        except Exception:
            pass

    def close_spider(self, spider):
        try:
            self._emit_quality_report()
        except Exception:
            pass
        self.db.close()

    def _emit_quality_report(self) -> None:
        """Generate the discovery quality report and log + publish to metrics."""
        report = self.analytics.generate_report()
        log_event(
            self.db,
            "crawl_quality_report",
            "Discovery quality report",
            component="crawler.pipeline",
            details=report,
        )
        inst_cov = report.get("institution_coverage", {})
        doc_cov = report.get("document_type_coverage", {})
        prod_cov = report.get("product_coverage", {})
        set_coverage_metrics(
            institution_pct=inst_cov.get("pct", 0.0),
            doc_types_found=len(doc_cov.get("found_types", [])),
            product_types_found=len(prod_cov.get("by_product", {})),
        )

    def process_item(self, item: Dict[str, Any], spider):
        try:
            return self._process_item_safe(item, spider)
        except Exception as e:
            try:
                self.db.rollback()
            except Exception as rollback_err:
                logger.error("Database rollback failed in pipeline: %s", rollback_err)

            try:
                item_url = item.get("url") or item.get("pdf") if isinstance(item, dict) else None
                log_event(
                    self.db,
                    "pipeline_error",
                    f"Error processing item in pipeline: {str(e)}",
                    severity="ERROR",
                    component="crawler.pipeline",
                    details={"error": str(e), "item_url": item_url},
                )
            except Exception as log_err:
                logger.error(
                    "Failed to log pipeline error to database: %s. Original error: %s",
                    log_err,
                    e,
                )
            logger.exception("Error processing item in pipeline")
            return item

    def _process_item_safe(self, item: Dict[str, Any], spider):
        if not isinstance(item, dict):
            raise TypeError(f"Expected item to be dict-like, got {type(item).__name__}")
        if "pdf" in item:
            self._process_pdf_item(item)
        elif "url" in item and item.get("document_type"):
            self._process_discovery_item(item)
        return item

    def _institution_for_url(self, url: str) -> models.Institution:
        domain = get_domain(url)
        institution = self.db.query(models.Institution).filter_by(domain=domain).first()
        if institution:
            return institution

        config = self.registry.get(domain)
        if config:
            institution = models.Institution(**config.as_model_kwargs())
        else:
            institution = models.Institution(
                name=domain,
                category="unknown",
                institution_type="unknown",
                domain=domain,
                homepage_url=f"https://{domain}",
                crawl_priority=50,
                config={},
            )
        self.db.add(institution)
        self.db.commit()
        self.db.refresh(institution)
        return institution

    def _upsert_document(
        self,
        url: str,
        institution: models.Institution,
        item: Dict[str, Any],
    ) -> models.Document:
        normalized = normalize_url(url)
        document = self.db.query(models.Document).filter_by(normalized_url=normalized).first()
        if not document:
            document = models.Document(
                institution_id=institution.id,
                url=normalized,
                normalized_url=normalized,
                source_url=item.get("source"),
                source_page_url=item.get("source_page_url"),
                status="discovered",
            )
            self.db.add(document)

        if item.get("document_type"):
            document.document_type = item["document_type"]
            document.document_type_confidence = item.get("document_confidence")
        document.discovery_score = item.get("discovery_score", document.discovery_score)
        document.source_url = item.get("source", document.source_url)
        document.source_page_url = item.get("source_page_url", document.source_page_url)
        self.db.commit()
        self.db.refresh(document)
        return document

    def _process_discovery_item(self, item: Dict[str, Any]) -> None:
        url = normalize_url(item["url"])
        institution = self._institution_for_url(url)
        document = self._upsert_document(url, institution, item)
        log_event(
            self.db,
            "document_discovered",
            "Document-like page discovered",
            component="crawler.pipeline",
            details={"document_id": document.id, "url": url, "document_type": document.document_type},
        )

    def _next_version_number(self, document_id: int) -> int:
        current = (
            self.db.query(func.max(models.DocumentVersion.version_number))
            .filter(models.DocumentVersion.document_id == document_id)
            .scalar()
        )
        return int(current or 0) + 1

    def _mark_prior_versions_not_current(self, document_id: int) -> None:
        self.db.query(models.DocumentVersion).filter(
            models.DocumentVersion.document_id == document_id,
            models.DocumentVersion.is_current.is_(True),
        ).update({"is_current": False})

    def _process_pdf_item(self, item: Dict[str, Any]) -> None:
        start_ts = time.monotonic()
        url = normalize_url(item["pdf"])
        institution = self._institution_for_url(url)
        document = self._upsert_document(url, institution, item)

        download = download_file(url)
        if not download:
            document.status = "download_failed"
            self.db.commit()
            log_event(
                self.db,
                "download_failure",
                "Document download failed",
                severity="ERROR",
                component="crawler.pipeline",
                details={"document_id": document.id, "url": url},
            )
            try:
                record_crawl_failure("download")
            except Exception:
                pass
            return

        # Incremental crawling: server confirmed the content has not changed.
        if download.unchanged:
            document.status = "unchanged"
            self.db.commit()
            log_event(
                self.db,
                "download_unchanged",
                "Server returned 304 Not Modified — skipping re-processing",
                component="crawler.pipeline",
                details={"document_id": document.id, "url": url},
            )
            return

        # MIME verification: sniff magic bytes and override the HTTP Content-Type
        # when they disagree (e.g. server sends application/octet-stream for a PDF).
        verified_mime = verify_mime(download.path, download.content_type)

        digest = file_sha256(download.path)
        existing_for_document = (
            self.db.query(models.DocumentVersion)
            .filter_by(document_id=document.id, sha256=digest)
            .first()
        )
        if existing_for_document:
            document.current_version_id = existing_for_document.id
            document.downloaded = True
            document.status = "unchanged"
            self.db.commit()
            log_event(
                self.db,
                "download_success",
                "Existing document version reused",
                component="crawler.pipeline",
                details={"document_id": document.id, "version_id": existing_for_document.id, "sha256": digest},
            )
            return

        duplicate_version = (
            self.db.query(models.DocumentVersion)
            .filter(models.DocumentVersion.sha256 == digest)
            .order_by(models.DocumentVersion.created_at.asc())
            .first()
        )

        extraction = extract_pdf(download.path)
        raw_text = extraction.raw_text
        ocr_text = None
        if not raw_text or len(raw_text.strip()) < 300:
            ocr_text = ocr_pdf(download.path)
            if not ocr_text:
                try:
                    record_ocr_failure("empty_or_failed")
                except Exception:
                    pass

        text_for_analysis = "\n".join(part for part in (raw_text, ocr_text or "") if part)
        fingerprint = text_fingerprint(text_for_analysis)
        if duplicate_version is None and fingerprint:
            duplicate_version = (
                self.db.query(models.DocumentVersion)
                .filter(models.DocumentVersion.fingerprint == fingerprint)
                .order_by(models.DocumentVersion.created_at.asc())
                .first()
            )
        detected = detect_document_with_confidence(text_for_analysis, url=url)
        if detected.document_type and (
            not document.document_type
            or detected.confidence >= (document.document_type_confidence or 0)
        ):
            document.document_type = detected.document_type
            document.document_type_confidence = detected.confidence

        # Language detection on the full extracted text.
        doc_language = detect_language(text_for_analysis)

        classifications = classify_document(text_for_analysis)
        primary = classify_primary_product(text_for_analysis)
        if primary:
            document.product_type = primary["product"]
            document.product_confidence = primary["confidence"]
            self.analytics.record_product(primary["product"])

        self._mark_prior_versions_not_current(document.id)
        version = models.DocumentVersion(
            document_id=document.id,
            sha256=digest,
            fingerprint=fingerprint,
            duplicate_of_version_id=duplicate_version.id if duplicate_version else None,
            version_number=self._next_version_number(document.id),
            source_file_name=download.path.name,
            file_path=str(download.path),
            file_size=download.file_size,
            page_count=extraction.page_count,
            mime_type=verified_mime,
            is_current=True,
            extracted=bool(text_for_analysis.strip()),
            ocr_performed=ocr_text is not None,
        )
        self.db.add(version)
        self.db.commit()
        self.db.refresh(version)

        document.current_version_id = version.id
        document.downloaded = True
        document.status = "downloaded"
        self.db.add(document)

        extracted_text = models.ExtractedText(
            document_version_id=version.id,
            raw_text=raw_text or None,
            ocr_text=ocr_text or None,
            text_fingerprint=fingerprint,
            extraction_method=extraction.extraction_method,
            page_metadata={
                "pages": extraction.pages,
                "classifications": classifications,
                "document_detection": detected.as_dict(),
                "language": doc_language,
                "mime_verified": verified_mime,
            },
        )
        self.db.add(extracted_text)
        self.db.commit()

        # Prefer page-aware clause extraction when per-page text is available
        # Prefer page-aware clause extraction but also include text-level matches
        page_clauses = []
        try:
            page_clauses = extract_clauses(text_for_analysis, extraction.pages)
        except Exception:
            page_clauses = []

        text_clauses = extract_clauses(text_for_analysis)

        def _clause_key(c: dict) -> tuple:
            clause_type = c.get("type") or c.get("clause_type") or ""
            clause_text = (c.get("text") or c.get("matched_text") or "").strip().lower()
            return (clause_type, clause_text)

        merged = list(page_clauses)
        seen = { _clause_key(c) for c in merged }
        for c in text_clauses:
            k = _clause_key(c)
            if k not in seen:
                merged.append(c)
                seen.add(k)

        clauses = merged
        for clause_result in clauses:
            self.db.add(
                models.Clause(
                    document_version_id=version.id,
                    clause_type=clause_result.get("type"),
                    matched_text=clause_result.get("text") or "",
                    confidence=clause_result.get("confidence"),
                    page_number=clause_result.get("page"),
                    extras={key: value for key, value in clause_result.items() if key not in {"type", "text", "confidence", "page"}},
                )
            )
        self.db.commit()

        # Financial extraction (page-aware when pages exist)
        financials = []
        try:
            fe = FinancialExtractor()
            if extraction.pages:
                financials = fe.extract_from_pages(extraction.pages)
            else:
                financials = fe.extract_from_pages([{"page_number": None, "text": text_for_analysis}])
        except Exception:
            financials = []

        for fin in financials:
            self.db.add(
                models.FinancialField(
                    document_version_id=version.id,
                    field_name=fin.get("field_name"),
                    value=fin.get("value"),
                    unit=fin.get("unit"),
                    confidence=fin.get("confidence"),
                    matched_text=fin.get("matched_text"),
                    page_number=fin.get("source_page"),
                    extras={k: v for k, v in fin.items() if k not in {"field_name", "value", "unit", "confidence", "matched_text", "source_page"}},
                )
            )
            try:
                record_extraction_count(fin.get("field_name") or "unknown")
            except Exception:
                pass
        self.db.commit()

        # Assess combined risk using clauses and financials
        risk = assess_risk(clauses, financials)
        self.db.add(
            models.RiskAssessment(
                document_version_id=version.id,
                risk_level=risk.get("risk_level") or risk.get("level"),
                score=risk.get("overall_risk_score") or risk.get("score"),
                rationale=risk.get("rationale"),
                details=risk,
            )
        )
        self.db.commit()

        indexed_vectors = 0
        try:
            from vector.indexer import index_document_version

            indexed_vectors = index_document_version(self.db, version.id)
            log_event(
                self.db,
                "vector_index_success",
                "Document vectors indexed",
                component="crawler.pipeline",
                details={"document_id": document.id, "version_id": version.id, "vectors": indexed_vectors},
            )
        except Exception as exc:
            log_event(
                self.db,
                "vector_index_failure",
                "Document vector indexing skipped or failed",
                severity="WARNING",
                component="crawler.pipeline",
                details={"document_id": document.id, "version_id": version.id, "error": str(exc)},
            )

        log_event(
            self.db,
            "classification_results",
            "Document intelligence pipeline completed",
            component="crawler.pipeline",
            details={
                "document_id": document.id,
                "version_id": version.id,
                "document_type": document.document_type,
                "product_type": document.product_type,
                "risk_level": risk.get("level"),
                "duplicate_of_version_id": version.duplicate_of_version_id,
                "indexed_vectors": indexed_vectors,
            },
        )
        # record processing metrics
        try:
            elapsed = time.monotonic() - start_ts
            observe_processing_latency(elapsed)
            record_document_processed()
        except Exception:
            pass
