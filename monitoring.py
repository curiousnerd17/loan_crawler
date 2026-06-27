from __future__ import annotations

from typing import Tuple

try:
    from prometheus_client import Counter, Histogram, generate_latest, REGISTRY, CONTENT_TYPE_LATEST
    from prometheus_client import Gauge

    # Counters
    DOCUMENTS_PROCESSED = Counter("loancrawler_documents_processed_total", "Documents processed by the pipeline")
    CRAWL_JOBS = Counter("loancrawler_crawl_jobs_total", "Crawl jobs started/completed", ["status"])
    CRAWL_FAILURES = Counter("loancrawler_crawl_failures_total", "Crawl failures by reason", ["reason"])
    OCR_FAILURES = Counter("loancrawler_ocr_failures_total", "OCR failures by reason", ["reason"])
    EXTRACTION_FAILURES = Counter("loancrawler_extraction_failures_total", "Extraction failures by component", ["component"])
    EXTRACTION_COUNTS = Counter("loancrawler_extraction_counts_total", "Counts of extracted financial fields", ["field_name"])

    # Latency histogram for processing a document
    PROCESSING_LATENCY = Histogram(
        "loancrawler_processing_latency_seconds",
        "Time taken to process a document through the pipeline",
        buckets=(0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0),
    )

    # Simple gauges for quick health metrics (optional)
    INSTITUTIONS_GAUGE = Gauge("loancrawler_institutions_total", "Number of known institutions")

    # Discovery-layer coverage gauges (set at spider close via CrawlAnalytics)
    INSTITUTION_COVERAGE_PCT = Gauge(
        "loancrawler_institution_coverage_pct",
        "Percentage of registry institutions with ≥1 document discovered in last crawl",
    )
    DOCUMENT_TYPES_FOUND = Gauge(
        "loancrawler_document_types_found_total",
        "Number of distinct document types discovered in last crawl",
    )
    PRODUCT_TYPES_FOUND = Gauge(
        "loancrawler_product_types_found_total",
        "Number of distinct product types classified in last crawl",
    )


    def metrics_response() -> Tuple[bytes, str]:
        """Return prometheus metrics payload and content type for HTTP responses."""
        payload = generate_latest(REGISTRY)
        return payload, CONTENT_TYPE_LATEST


    def record_document_processed() -> None:
        DOCUMENTS_PROCESSED.inc()


    def record_crawl_job(status: str = "started") -> None:
        CRAWL_JOBS.labels(status=status).inc()


    def record_crawl_failure(reason: str = "unknown") -> None:
        CRAWL_FAILURES.labels(reason=reason).inc()


    def record_ocr_failure(reason: str = "unknown") -> None:
        OCR_FAILURES.labels(reason=reason).inc()


    def record_extraction_failure(component: str = "pdf_extractor") -> None:
        EXTRACTION_FAILURES.labels(component=component).inc()


    def record_extraction_count(field_name: str) -> None:
        try:
            EXTRACTION_COUNTS.labels(field_name=field_name).inc()
        except Exception:
            # defensive: avoid breaking pipeline if metric registration fails
            pass


    def observe_processing_latency(seconds: float) -> None:
        try:
            PROCESSING_LATENCY.observe(seconds)
        except Exception:
            pass


    def set_institutions_count(n: int) -> None:
        try:
            INSTITUTIONS_GAUGE.set(n)
        except Exception:
            pass


    def set_coverage_metrics(
        institution_pct: float,
        doc_types_found: int,
        product_types_found: int,
    ) -> None:
        try:
            INSTITUTION_COVERAGE_PCT.set(institution_pct)
            DOCUMENT_TYPES_FOUND.set(doc_types_found)
            PRODUCT_TYPES_FOUND.set(product_types_found)
        except Exception:
            pass

except Exception:
    # prometheus_client not available; provide no-op fallbacks so tests/workers can run
    class _NoOp:
        def labels(self, *args, **kwargs):
            return self

        def inc(self, *args, **kwargs):
            return None

        def observe(self, *args, **kwargs):
            return None

        def set(self, *args, **kwargs):
            return None


    DOCUMENTS_PROCESSED = _NoOp()
    CRAWL_JOBS = _NoOp()
    CRAWL_FAILURES = _NoOp()
    OCR_FAILURES = _NoOp()
    EXTRACTION_FAILURES = _NoOp()
    EXTRACTION_COUNTS = _NoOp()
    PROCESSING_LATENCY = _NoOp()
    INSTITUTIONS_GAUGE = _NoOp()


    def metrics_response() -> Tuple[bytes, str]:
        return b"", "text/plain; version=0.0.4; charset=utf-8"


    def record_document_processed() -> None:
        return None


    def record_crawl_job(status: str = "started") -> None:
        return None


    def record_crawl_failure(reason: str = "unknown") -> None:
        return None


    def record_ocr_failure(reason: str = "unknown") -> None:
        return None


    def record_extraction_failure(component: str = "pdf_extractor") -> None:
        return None


    def record_extraction_count(field_name: str) -> None:
        return None


    def observe_processing_latency(seconds: float) -> None:
        return None


    def set_institutions_count(n: int) -> None:
        return None


    def set_coverage_metrics(
        institution_pct: float,
        doc_types_found: int,
        product_types_found: int,
    ) -> None:
        return None
