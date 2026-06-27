from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import func
from sqlalchemy.orm import scoped_session

from crawler.analytics import CrawlAnalytics
from crawler.classification import DocumentSignals, get_default_engine
from crawler.clauses.engine import extract_clauses
from crawler.config import registry_by_domain
from crawler.downloader import ETagCache, download_file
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

# Default per-domain politeness delay (seconds) for direct document downloads;
# overridable via the DOC_DOWNLOAD_DELAY env var.
_DEFAULT_DOC_DOWNLOAD_DELAY = 1.0


@dataclass
class _PdfAnalysis:
    """Intermediate results carried between the decomposed pipeline steps.

    Keeping these in a small value object (rather than a dozen local variables in
    one giant method) is what makes the per-stage helpers below independently
    readable and unit-testable.
    """

    extraction: Any
    raw_text: str
    ocr_text: Optional[str]
    text_for_analysis: str
    fingerprint: str
    duplicate_version_id: Optional[int]
    classification: Any
    classifications: List[dict]
    language: str
    verified_mime: str


class DocumentPipeline:
    """Download, version, extract, classify, and persist discovered loan documents.

    Execution model
    ---------------
    ``process_item`` runs inside Scrapy's Twisted reactor thread.  The actual
    download → extract → classify → persist work is blocking (network I/O, PDF
    parsing, DB writes), so doing it inline would stall the reactor and serialize
    the whole crawl.  We therefore offload it to the reactor's thread pool via
    ``deferToThread`` when a reactor is running, and fall back to synchronous
    execution otherwise (scripts / unit tests).  Because work runs on worker
    threads, the SQLAlchemy session is a thread-local ``scoped_session`` and
    analytics mutations are lock-guarded.
    """

    # ── lifecycle ────────────────────────────────────────────────────────────

    def open_spider(self, spider):
        # Session-per-thread: a single Session is not thread-safe, and items are
        # processed on worker threads (see process_item).  scoped_session hands
        # each thread its own Session while keeping every ``self.db.<op>`` call
        # site unchanged.
        self.db = scoped_session(db_session.SessionLocal)
        self.registry = registry_by_domain()
        # Capture analytics accumulator created by DiscoverySpider (or subclasses).
        # Falls back to a fresh instance so the pipeline works with any spider.
        self.analytics: CrawlAnalytics = getattr(spider, "analytics", CrawlAnalytics())
        # Analytics counters are mutated from worker threads → guard them.
        self._analytics_lock = threading.Lock()
        # The classification engine is the gateway of the intelligence pipeline.
        # Shared (cached) instance so batch crawls pay no per-document setup cost.
        self.classification_engine = get_default_engine()
        # Incremental crawling: conditional-GET (ETag / Last-Modified) cache,
        # shared across this crawl and persisted on close.
        self.etag_cache = ETagCache()
        # Per-domain politeness spacing for direct document downloads (these
        # bypass Scrapy's DOWNLOAD_DELAY / AUTOTHROTTLE).
        self._download_delay = float(
            os.environ.get("DOC_DOWNLOAD_DELAY", _DEFAULT_DOC_DOWNLOAD_DELAY)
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
        try:
            self.etag_cache.save()
        except Exception:
            pass
        try:
            self.db.remove()
        except Exception:
            pass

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

    # ── entry point / reactor offload (H1) ───────────────────────────────────

    def _offload_to_thread(self):
        """Return Twisted's ``deferToThread`` when a reactor is running, else None.

        Doing the blocking item work on the reactor thread would freeze the event
        loop and nullify Scrapy's concurrency.  When Twisted is present and its
        reactor is running we offload to the reactor thread pool; otherwise
        (unit tests, plain scripts) we run synchronously and return the item, so
        the public ``process_item`` contract is preserved.
        """
        try:
            from twisted.internet import reactor
            from twisted.internet.threads import deferToThread
        except Exception:
            return None
        if not getattr(reactor, "running", False):
            return None
        return deferToThread

    def process_item(self, item: Dict[str, Any], spider):
        offload = self._offload_to_thread()
        if offload is not None:
            return offload(self._process_item_blocking, item, spider)
        return self._process_item_blocking(item, spider)

    def _process_item_blocking(self, item: Dict[str, Any], spider):
        """Error-isolated unit of work for a single item (runs on a worker thread)."""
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
        finally:
            # Return this thread's Session to a clean state for the next item
            # (session-per-item semantics on top of the thread-local scope).
            try:
                self.db.remove()
            except Exception:
                pass

    def _process_item_safe(self, item: Dict[str, Any], spider):
        if not isinstance(item, dict):
            raise TypeError(f"Expected item to be dict-like, got {type(item).__name__}")
        if "pdf" in item:
            self._process_pdf_item(item)
        elif "url" in item and item.get("document_type"):
            self._process_discovery_item(item)
        return item

    # ── shared persistence helpers ───────────────────────────────────────────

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

    # ── PDF item: orchestration (M5 decomposition) ───────────────────────────

    def _process_pdf_item(self, item: Dict[str, Any]) -> None:
        start_ts = time.monotonic()
        url = normalize_url(item["pdf"])
        institution = self._institution_for_url(url)
        document = self._upsert_document(url, institution, item)

        download = self._download_document(url)
        if download is None:
            self._record_download_failure(document, url)
            return
        if download.unchanged:
            self._record_unchanged(document, url)
            return

        # MIME verification: sniff magic bytes and override the HTTP Content-Type
        # when they disagree (e.g. server sends application/octet-stream for a PDF).
        verified_mime = verify_mime(download.path, download.content_type)
        digest = file_sha256(download.path)

        if self._reuse_existing_version(document, digest):
            return

        analysis = self._analyze_document(item, url, institution, download, digest, verified_mime)
        version = self._persist_version(document, download, digest, analysis)
        risk, indexed_vectors = self._persist_intelligence(document, version, analysis)
        self._finalize(document, version, risk, indexed_vectors, start_ts)

    # ── PDF item: stages ─────────────────────────────────────────────────────

    def _download_document(self, url: str):
        """Fetch the document politely and incrementally (M1, M2).

        Sends conditional-GET headers from the shared ETag cache (incremental
        crawling), consults robots.txt, and spaces requests per-domain.
        """
        return download_file(
            url,
            etag_cache=self.etag_cache,
            check_robots=True,
            domain_delay=self._download_delay,
        )

    def _record_download_failure(self, document: models.Document, url: str) -> None:
        document.status = "download_failed"
        log_event(
            self.db,
            "download_failure",
            "Document download failed",
            severity="ERROR",
            component="crawler.pipeline",
            details={"document_id": document.id, "url": url},
            commit=False,
        )
        self.db.commit()
        try:
            record_crawl_failure("download")
        except Exception:
            pass

    def _record_unchanged(self, document: models.Document, url: str) -> None:
        # Incremental crawling: server confirmed the content has not changed.
        document.status = "unchanged"
        log_event(
            self.db,
            "download_unchanged",
            "Server returned 304 Not Modified — skipping re-processing",
            component="crawler.pipeline",
            details={"document_id": document.id, "url": url},
            commit=False,
        )
        self.db.commit()

    def _reuse_existing_version(self, document: models.Document, digest: str) -> bool:
        existing = (
            self.db.query(models.DocumentVersion)
            .filter_by(document_id=document.id, sha256=digest)
            .first()
        )
        if not existing:
            return False
        document.current_version_id = existing.id
        document.downloaded = True
        document.status = "unchanged"
        log_event(
            self.db,
            "download_success",
            "Existing document version reused",
            component="crawler.pipeline",
            details={"document_id": document.id, "version_id": existing.id, "sha256": digest},
            commit=False,
        )
        self.db.commit()
        return True

    def _analyze_document(
        self,
        item: Dict[str, Any],
        url: str,
        institution: models.Institution,
        download,
        digest: str,
        verified_mime: str,
    ) -> _PdfAnalysis:
        """Extract text, detect duplicates, language and classification (no writes)."""
        duplicate = (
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
        if duplicate is None and fingerprint:
            duplicate = (
                self.db.query(models.DocumentVersion)
                .filter(models.DocumentVersion.fingerprint == fingerprint)
                .order_by(models.DocumentVersion.created_at.asc())
                .first()
            )

        doc_language = detect_language(text_for_analysis)

        # Document Classification Engine — the gateway of the intelligence
        # pipeline.  Fuses independent signals (filename, URL, title, headings,
        # body text, repeated phrases, institution profile) into explainable,
        # versioned, multi-label predictions.  Downstream code depends only on
        # the engine interface, so a future ML/LLM classifier can replace the
        # rule engine without changing this call site.
        signals = DocumentSignals.from_item(
            item,
            text=text_for_analysis,
            url=url,
            filename=download.path.name,
            institution_type=getattr(institution, "institution_type", None),
            institution_category=getattr(institution, "category", None),
            language=doc_language,
        )
        classification = self.classification_engine.classify(signals)

        return _PdfAnalysis(
            extraction=extraction,
            raw_text=raw_text,
            ocr_text=ocr_text,
            text_for_analysis=text_for_analysis,
            fingerprint=fingerprint,
            duplicate_version_id=duplicate.id if duplicate else None,
            classification=classification,
            classifications=[p.as_dict() for p in classification.products],
            language=doc_language,
            verified_mime=verified_mime,
        )

    def _persist_version(
        self,
        document: models.Document,
        download,
        digest: str,
        analysis: _PdfAnalysis,
    ) -> models.DocumentVersion:
        """Apply classification to the document and persist a new version + text.

        Uses ``flush()`` (not ``commit()``) so the whole item is written in a
        single transaction, committed once in :meth:`_finalize` (M3).
        """
        doc_pred = analysis.classification.document_type
        if doc_pred.label != "UNKNOWN" and (
            not document.document_type
            or doc_pred.confidence >= (document.document_type_confidence or 0)
        ):
            document.document_type = doc_pred.label
            document.document_type_confidence = doc_pred.confidence

        product_pred = analysis.classification.product
        if product_pred.label != "UNKNOWN":
            document.product_type = product_pred.label
            document.product_confidence = product_pred.confidence
            with self._analytics_lock:
                self.analytics.record_product(product_pred.label)

        self._mark_prior_versions_not_current(document.id)
        version = models.DocumentVersion(
            document_id=document.id,
            sha256=digest,
            fingerprint=analysis.fingerprint,
            duplicate_of_version_id=analysis.duplicate_version_id,
            version_number=self._next_version_number(document.id),
            source_file_name=download.path.name,
            file_path=str(download.path),
            file_size=download.file_size,
            page_count=analysis.extraction.page_count,
            mime_type=analysis.verified_mime,
            is_current=True,
            extracted=bool(analysis.text_for_analysis.strip()),
            ocr_performed=analysis.ocr_text is not None,
        )
        self.db.add(version)
        self.db.flush()  # assign version.id without committing

        document.current_version_id = version.id
        document.downloaded = True
        document.status = "downloaded"
        self.db.add(document)

        extracted_text = models.ExtractedText(
            document_version_id=version.id,
            raw_text=analysis.raw_text or None,
            ocr_text=analysis.ocr_text or None,
            text_fingerprint=analysis.fingerprint,
            extraction_method=analysis.extraction.extraction_method,
            page_metadata={
                "pages": analysis.extraction.pages,
                "classifications": analysis.classifications,
                "document_detection": analysis.classification.document_type.as_dict(),
                "classification": analysis.classification.as_dict(),
                "language": analysis.language,
                "mime_verified": analysis.verified_mime,
            },
        )
        self.db.add(extracted_text)
        self.db.flush()
        return version

    def _extract_merged_clauses(self, analysis: _PdfAnalysis) -> List[dict]:
        # Prefer page-aware clause extraction but also include text-level matches.
        page_clauses: List[dict] = []
        try:
            page_clauses = extract_clauses(analysis.text_for_analysis, analysis.extraction.pages)
        except Exception:
            page_clauses = []

        text_clauses = extract_clauses(analysis.text_for_analysis)

        def _clause_key(c: dict) -> tuple:
            clause_type = c.get("type") or c.get("clause_type") or ""
            clause_text = (c.get("text") or c.get("matched_text") or "").strip().lower()
            return (clause_type, clause_text)

        merged = list(page_clauses)
        seen = {_clause_key(c) for c in merged}
        for c in text_clauses:
            k = _clause_key(c)
            if k not in seen:
                merged.append(c)
                seen.add(k)
        return merged

    def _persist_intelligence(
        self,
        document: models.Document,
        version: models.DocumentVersion,
        analysis: _PdfAnalysis,
    ):
        """Persist clauses, financial fields, risk and vectors (single transaction)."""
        clauses = self._extract_merged_clauses(analysis)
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
        self.db.flush()

        # Financial extraction (page-aware when pages exist)
        financials: List[dict] = []
        try:
            fe = FinancialExtractor()
            if analysis.extraction.pages:
                financials = fe.extract_from_pages(analysis.extraction.pages)
            else:
                financials = fe.extract_from_pages(
                    [{"page_number": None, "text": analysis.text_for_analysis}]
                )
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
        self.db.flush()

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
        self.db.flush()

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
                commit=False,
            )
        except Exception as exc:
            log_event(
                self.db,
                "vector_index_failure",
                "Document vector indexing skipped or failed",
                severity="WARNING",
                component="crawler.pipeline",
                details={"document_id": document.id, "version_id": version.id, "error": str(exc)},
                commit=False,
            )
        return risk, indexed_vectors

    def _finalize(
        self,
        document: models.Document,
        version: models.DocumentVersion,
        risk: dict,
        indexed_vectors: int,
        start_ts: float,
    ) -> None:
        """Emit the completion log and commit the whole item in one transaction (M3)."""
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
            commit=False,
        )
        # Single commit for the entire version + extracted text + clauses +
        # financials + risk + log rows.
        self.db.commit()

        try:
            elapsed = time.monotonic() - start_ts
            observe_processing_latency(elapsed)
            record_document_processed()
        except Exception:
            pass
