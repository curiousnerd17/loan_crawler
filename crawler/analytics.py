from __future__ import annotations

import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from crawler.document_detector import DOCUMENT_RULES

# All document types defined in the detector — used to compute "missing" types.
ALL_DOCUMENT_TYPES: frozenset[str] = frozenset(DOCUMENT_RULES.keys())


@dataclass
class CrawlAnalytics:
    """Per-crawl discovery statistics accumulated in memory.

    Lifecycle
    ---------
    ``DiscoverySpider.__init__`` creates one instance and stores it as
    ``self.analytics``.  ``DocumentPipeline.open_spider`` captures it via
    ``getattr(spider, 'analytics', None)``.  The pipeline calls
    :meth:`record_product` as each PDF is processed so product coverage is
    filled in.  ``DocumentPipeline.close_spider`` calls
    :meth:`generate_report` and logs the result.

    No database dependency: all data lives in Python counters so the object
    can be constructed and tested without a running DB.
    """

    # Domains extracted from the institution registry at spider start.
    # Used to compute the fraction of known institutions that were reached.
    registry_domains: frozenset[str] = field(default_factory=frozenset)

    # ── internal accumulators ────────────────────────────────────────────────
    _pages_crawled: int = field(default=0, init=False, repr=False)
    _pages_by_domain: Counter = field(default_factory=Counter, init=False, repr=False)
    _docs_by_type: Counter = field(default_factory=Counter, init=False, repr=False)
    _docs_by_product: Counter = field(default_factory=Counter, init=False, repr=False)
    _doc_types_by_domain: defaultdict = field(
        default_factory=lambda: defaultdict(set), init=False, repr=False
    )
    _confidence_dist: Counter = field(default_factory=Counter, init=False, repr=False)
    _language_dist: Counter = field(default_factory=Counter, init=False, repr=False)
    _confidence_sum: float = field(default=0.0, init=False, repr=False)
    _confidence_n: int = field(default=0, init=False, repr=False)
    _start_ts: float = field(default_factory=time.monotonic, init=False, repr=False)

    # ── recording methods ────────────────────────────────────────────────────

    def record_page(self, domain: str, language: str = "en") -> None:
        """Record that a page on *domain* was successfully fetched and parsed."""
        self._pages_crawled += 1
        self._pages_by_domain[domain] += 1
        self._language_dist[language] += 1

    def record_discovery(
        self,
        *,
        domain: str,
        doc_type: str | None,
        confidence: float = 0.0,
        language: str = "en",
    ) -> None:
        """Record a discovered document link or page detection.

        Called for every item that passes the detection threshold, whether it
        is a PDF link or an HTML page whose content matches a document type.
        """
        if doc_type:
            self._docs_by_type[doc_type] += 1
            self._doc_types_by_domain[domain].add(doc_type)

        bucket = (
            "high" if confidence >= 0.9
            else "medium" if confidence >= 0.7
            else "low"
        )
        self._confidence_dist[bucket] += 1
        self._confidence_sum += confidence
        self._confidence_n += 1

    def record_product(self, product_type: str) -> None:
        """Record a product type classification (called by the pipeline)."""
        if product_type:
            self._docs_by_product[product_type] += 1

    # ── coverage queries ─────────────────────────────────────────────────────

    def institution_coverage(self) -> dict[str, Any]:
        """Fraction of registry institutions with ≥1 document discovered."""
        if not self.registry_domains:
            return {"covered": 0, "total": 0, "pct": 0.0, "missing_domains": []}
        covered = set(self._doc_types_by_domain.keys()) & self.registry_domains
        missing = sorted(self.registry_domains - covered)
        return {
            "covered": len(covered),
            "total": len(self.registry_domains),
            "pct": round(len(covered) / len(self.registry_domains) * 100, 1),
            "missing_domains": missing,
        }

    def document_type_coverage(self) -> dict[str, Any]:
        """Per document-type counts and institution-level coverage statistics."""
        found = set(self._docs_by_type.keys())
        missing = sorted(ALL_DOCUMENT_TYPES - found)
        # How many distinct institutions have each document type?
        institution_count_per_type = {
            dt: sum(1 for types in self._doc_types_by_domain.values() if dt in types)
            for dt in ALL_DOCUMENT_TYPES
        }
        return {
            "found_types": sorted(found),
            "missing_types": missing,
            "institution_count_per_type": institution_count_per_type,
            "total_per_type": dict(self._docs_by_type.most_common()),
        }

    def product_coverage(self) -> dict[str, Any]:
        """Product-type distribution across all pipeline-processed documents."""
        return {
            "total_classified": sum(self._docs_by_product.values()),
            "by_product": dict(self._docs_by_product.most_common()),
        }

    # ── quality report ───────────────────────────────────────────────────────

    def generate_report(self) -> dict[str, Any]:
        """Return a structured quality report for the completed crawl session."""
        elapsed = time.monotonic() - self._start_ts
        avg_conf = (
            round(self._confidence_sum / self._confidence_n, 4)
            if self._confidence_n
            else 0.0
        )
        return {
            "elapsed_seconds": round(elapsed, 2),
            "pages_crawled": self._pages_crawled,
            "domains_seen": len(self._pages_by_domain),
            "documents_found": sum(self._docs_by_type.values()),
            "average_confidence": avg_conf,
            "confidence_distribution": dict(self._confidence_dist),
            "language_distribution": dict(self._language_dist),
            "institution_coverage": self.institution_coverage(),
            "document_type_coverage": self.document_type_coverage(),
            "product_coverage": self.product_coverage(),
        }
