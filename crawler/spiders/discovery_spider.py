from __future__ import annotations

from urllib.parse import urlparse

import scrapy

from crawler.analytics import CrawlAnalytics
from crawler.document_detector import detect_document_with_confidence
from crawler.language_detection import detect_language
from crawler.config import registry_by_domain
from crawler.utils import (
    crawl_priority,
    get_domain,
    is_calendar_trap,
    is_document_url,
    is_probably_pdf_url,
    normalize_url,
    same_domain,
    should_skip_asset_url,
)


class DiscoverySpider(scrapy.Spider):
    name = "discovery_spider"

    custom_settings = {
        "PLAYWRIGHT_BROWSER_TYPE": "chromium",
        "DOWNLOAD_HANDLERS": {
            "http": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
            "https": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
        },
    }

    def __init__(self, start_url=None, max_pages=250, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.start_urls = [normalize_url(start_url)] if start_url else []
        self.max_pages = int(max_pages or 250)
        self.visited: set[str] = set()
        self.pages_seen = 0
        self.start_netloc = urlparse(self.start_urls[0]).netloc if self.start_urls else None
        # Load registry mapping domain -> InstitutionConfig
        self._registry = registry_by_domain()
        # Analytics accumulator — pipeline reads this via getattr(spider, 'analytics')
        self.analytics = CrawlAnalytics(
            registry_domains=frozenset(self._registry.keys())
        )

    def _normalize_netloc(self, netloc: str) -> str:
        """Normalize a netloc by stripping port/auth and lowercasing."""
        if not netloc:
            return ""
        if "@" in netloc:
            netloc = netloc.split("@", 1)[-1]
        netloc = netloc.split(":", 1)[0]
        return netloc.lower()

    def _find_registry_inst_for_netloc(self, netloc: str):
        """Find the best matching InstitutionConfig for a request netloc."""
        norm = self._normalize_netloc(netloc)
        if not norm:
            return None

        inst = self._registry.get(norm)
        if inst:
            return inst

        candidates = []
        for key, cfg in self._registry.items():
            key_norm = self._normalize_netloc(key)
            if not key_norm:
                continue
            if norm == key_norm or norm.endswith("." + key_norm) or key_norm.endswith("." + norm):
                candidates.append((key_norm, cfg))

        if not candidates:
            return None

        candidates.sort(key=lambda t: len(t[0]), reverse=True)
        return candidates[0][1]

    def parse(self, response):
        normalized_response_url = normalize_url(response.url)
        if normalized_response_url in self.visited:
            return
        self.visited.add(normalized_response_url)
        self.pages_seen += 1

        # Language detection on the page body (capped to first 3000 chars).
        page_language = detect_language(response.text)
        page_domain = get_domain(response.url)
        self.analytics.record_page(page_domain, language=page_language)

        page_detection = detect_document_with_confidence(response.text, url=response.url)
        if page_detection.document_type:
            self.analytics.record_discovery(
                domain=page_domain,
                doc_type=page_detection.document_type,
                confidence=page_detection.confidence,
                language=page_language,
            )
            yield {
                "url": normalized_response_url,
                "source": response.url,
                "source_page_url": response.url,
                "document_type": page_detection.document_type,
                "document_confidence": page_detection.confidence,
                "matched_terms": list(page_detection.matched_terms),
                "language": page_language,
            }

        if self.pages_seen >= self.max_pages:
            return

        for link in response.css("a"):
            href = link.attrib.get("href")
            if not href:
                continue

            absolute = normalize_url(response.urljoin(href))
            if not absolute.startswith(("http://", "https://")):
                continue
            if self.start_netloc and not same_domain(absolute, self.start_netloc):
                continue
            if is_calendar_trap(absolute) or should_skip_asset_url(absolute):
                continue

            anchor_text = " ".join(link.css("::text").getall())
            link_detection = detect_document_with_confidence(anchor_text, url=absolute)
            link_domain = get_domain(absolute)

            if is_probably_pdf_url(absolute) or is_document_url(absolute):
                if link_detection.document_type:
                    self.analytics.record_discovery(
                        domain=link_domain,
                        doc_type=link_detection.document_type,
                        confidence=link_detection.confidence,
                        language=page_language,
                    )
                yield {
                    "pdf": absolute,
                    "source": response.url,
                    "source_page_url": normalized_response_url,
                    "document_type": link_detection.document_type,
                    "document_confidence": link_detection.confidence,
                    "matched_terms": list(link_detection.matched_terms),
                    "discovery_score": crawl_priority(absolute) + link_detection.confidence,
                    "language": page_language,
                }
                continue

            if absolute in self.visited:
                continue

            # Decide whether this domain requires JS rendering (Playwright)
            domain_netloc = urlparse(absolute).netloc
            inst = self._find_registry_inst_for_netloc(domain_netloc)
            if inst and getattr(inst, "requires_js", False):
                yield scrapy.Request(
                    absolute,
                    callback=self.parse,
                    priority=crawl_priority(absolute),
                    meta={"playwright": True},
                    dont_filter=False,
                )
            else:
                yield scrapy.Request(
                    absolute,
                    callback=self.parse,
                    priority=crawl_priority(absolute),
                    dont_filter=False,
                )

    def closed(self, reason: str) -> None:
        """Log a discovery quality report when the spider finishes."""
        try:
            from crawler.structured_logging import get_logger
            report = self.analytics.generate_report()
            log = get_logger("crawler.discovery_spider")
            log.info(
                "Crawl session complete — quality report follows",
                extra={"component": "crawler.discovery_spider", "details": report},
            )
        except Exception:
            pass
