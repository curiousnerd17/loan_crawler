# Expanded GLM Source Bundle

This Markdown file contains the exact source code for the Phase 1 discovery files plus the additional crawler, database, Alembic, API, vector, and test files requested for GLM review.

## Included Files
- `crawler/spiders/discovery_spider.py`
- `crawler/spiders/bank_spider.py`
- `crawler/config.py`
- `crawler/institution_registry.json`
- `crawler/document_detector.py`
- `crawler/dupefilters.py`
- `crawler/scrapy_settings.py`
- `crawler/pipelines.py`
- `tests/test_document_detector.py`
- `tests/test_playwright_routing.py`
- `tests/test_playwright_startup.py`
- `tests/test_pipeline_integration.py`
- `crawler/utils.py`
- `crawler/downloader.py`
- `crawler/extractor.py`
- `crawler/fingerprint.py`
- `crawler/ocr.py`
- `crawler/structured_logging.py`
- `crawler/financial/__init__.py`
- `crawler/financial/detectors.py`
- `crawler/financial/engine.py`
- `crawler/risk/engine.py`
- `crawler/spiders/nbfc_spider.py`
- `crawler/clauses/README.md`
- `database/__init__.py`
- `database/models.py`
- `database/schema.sql`
- `database/session.py`
- `alembic/env.py`
- `alembic/script.py.mako`
- `alembic/versions/0001_initial.py`
- `alembic/versions/0002_add_financial_fields.py`
- `api/main.py`
- `api/crud.py`
- `api/schemas.py`
- `vector/encoder.py`
- `vector/indexer.py`
- `vector/qdrant_client.py`
- `tests/test_api_monitoring.py`
- `tests/test_classifier.py`
- `tests/test_clause_engine.py`
- `tests/test_clauses.py`
- `tests/test_financial_engine.py`
- `tests/test_ocr.py`
- `tests/test_risk_engine.py`
- `tests/test_utils.py`

**Total files included:** 46

---

# File: crawler/spiders/discovery_spider.py

## Purpose
Core Scrapy/Playwright traversal spider. Normalizes URLs, filters same-domain links, detects document-like pages, emits PDF/document items, and schedules follow-up requests.

## Code

```python
from __future__ import annotations

from urllib.parse import urlparse

import scrapy

from crawler.document_detector import detect_document_with_confidence
from crawler.config import registry_by_domain
from crawler.utils import (
    crawl_priority,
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

    def _normalize_netloc(self, netloc: str) -> str:
        """Normalize a netloc by stripping port/auth and lowercasing.

        Keeps subdomains intact (e.g. 'www.navi.com' -> 'www.navi.com').
        """
        if not netloc:
            return ""
        # Remove potential userinfo@ prefix
        if "@" in netloc:
            netloc = netloc.split("@", 1)[-1]
        # Remove port if present
        netloc = netloc.split(":", 1)[0]
        return netloc.lower()

    def _find_registry_inst_for_netloc(self, netloc: str):
        """Find the best matching InstitutionConfig for a request netloc.

        Matching rules:
        - exact match
        - request netloc endswith '.registry_key'
        - registry_key endswith '.request_netloc' (handles registry having 'www.' prefixed)
        Returns the most specific match (longest matching key) or None.
        """
        norm = self._normalize_netloc(netloc)
        if not norm:
            return None

        # try exact lookup first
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

        # prefer the most specific (longest) key
        candidates.sort(key=lambda t: len(t[0]), reverse=True)
        return candidates[0][1]

    def parse(self, response):
        normalized_response_url = normalize_url(response.url)
        if normalized_response_url in self.visited:
            return
        self.visited.add(normalized_response_url)
        self.pages_seen += 1

        page_detection = detect_document_with_confidence(response.text, url=response.url)
        if page_detection.document_type:
            yield {
                "url": normalized_response_url,
                "source": response.url,
                "source_page_url": response.url,
                "document_type": page_detection.document_type,
                "document_confidence": page_detection.confidence,
                "matched_terms": list(page_detection.matched_terms),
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

            if is_probably_pdf_url(absolute) or is_document_url(absolute):
                yield {
                    "pdf": absolute,
                    "source": response.url,
                    "source_page_url": normalized_response_url,
                    "document_type": link_detection.document_type,
                    "document_confidence": link_detection.confidence,
                    "matched_terms": list(link_detection.matched_terms),
                    "discovery_score": crawl_priority(absolute) + link_detection.confidence,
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
```

---

# File: crawler/spiders/bank_spider.py

## Purpose
Bank-specific spider class that inherits all discovery behavior from DiscoverySpider.

## Code

```python
from crawler.spiders.discovery_spider import DiscoverySpider


class BankSpider(DiscoverySpider):
    name = "bank_spider"
```

---

# File: crawler/config.py

## Purpose
Loads the institution registry, exposes start URLs, and maps domains to InstitutionConfig objects.

## Code

```python
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

REGISTRY_PATH = Path(__file__).with_name("institution_registry.json")


@dataclass(frozen=True)
class InstitutionConfig:
    name: str
    category: str
    institution_type: str
    homepage_url: str
    crawl_priority: int = 100
    active: bool = True
    requires_js: bool = False

    @property
    def domain(self) -> str:
        return urlparse(self.homepage_url).netloc.lower()

    def as_model_kwargs(self) -> dict:
        return {
            "name": self.name,
            "category": self.category,
            "institution_type": self.institution_type,
            "domain": self.domain,
            "homepage_url": self.homepage_url,
            "crawl_priority": self.crawl_priority,
            "active": self.active,
            "config": {},
        }


def load_registry(path: Path = REGISTRY_PATH) -> list[InstitutionConfig]:
    with open(path, "r", encoding="utf-8") as handle:
        rows = json.load(handle)
    return [InstitutionConfig(**row) for row in rows]


def all_start_urls(category: str | None = None) -> list[str]:
    institutions = load_registry()
    if category:
        institutions = [inst for inst in institutions if inst.category == category]
    return [inst.homepage_url for inst in institutions if inst.active]


def registry_by_domain() -> dict[str, InstitutionConfig]:
    return {institution.domain: institution for institution in load_registry()}
```

---

# File: crawler/institution_registry.json

## Purpose
Institution registry including HDFC homepage/domain, category, priority, and JavaScript-rendering flag.

## Code

```json
[
  {
    "name": "SBI",
    "category": "public_sector_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.sbi.co.in",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "PNB",
    "category": "public_sector_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.pnbindia.in",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Bank of Baroda",
    "category": "public_sector_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.bankofbaroda.in",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Canara Bank",
    "category": "public_sector_banks",
    "institution_type": "bank",
    "homepage_url": "https://canarabank.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Union Bank",
    "category": "public_sector_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.unionbankofindia.co.in",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Indian Bank",
    "category": "public_sector_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.indianbank.in",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Bank of India",
    "category": "public_sector_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.bankofindia.co.in",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "HDFC",
    "category": "private_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.hdfcbank.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "ICICI",
    "category": "private_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.icicibank.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Axis",
    "category": "private_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.axisbank.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Kotak",
    "category": "private_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.kotak.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "IndusInd",
    "category": "private_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.indusind.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Yes Bank",
    "category": "private_banks",
    "institution_type": "bank",
    "homepage_url": "https://www.yesbank.in",
    "crawl_priority": 100
  },
  {
    "name": "AU Small Finance Bank",
    "category": "small_finance_banks",
    "institution_type": "small_finance_bank",
    "homepage_url": "https://www.aubank.in",
    "crawl_priority": 90,
    "requires_js": false
  },
  {
    "name": "Equitas",
    "category": "small_finance_banks",
    "institution_type": "small_finance_bank",
    "homepage_url": "https://www.equitasbank.com",
    "crawl_priority": 90,
    "requires_js": false
  },
  {
    "name": "Ujjivan",
    "category": "small_finance_banks",
    "institution_type": "small_finance_bank",
    "homepage_url": "https://www.ujjivan.com",
    "crawl_priority": 90,
    "requires_js": false
  },
  {
    "name": "Jana",
    "category": "small_finance_banks",
    "institution_type": "small_finance_bank",
    "homepage_url": "https://www.janabank.com",
    "crawl_priority": 90,
    "requires_js": false
  },
  {
    "name": "ESAF",
    "category": "small_finance_banks",
    "institution_type": "small_finance_bank",
    "homepage_url": "https://www.esafbank.com",
    "crawl_priority": 90,
    "requires_js": false
  },
  {
    "name": "Airtel Payments Bank",
    "category": "payment_banks",
    "institution_type": "payment_bank",
    "homepage_url": "https://www.airtel.in/bank",
    "crawl_priority": 80,
    "requires_js": false
  },
  {
    "name": "India Post Payments Bank",
    "category": "payment_banks",
    "institution_type": "payment_bank",
    "homepage_url": "https://www.ippbonline.com",
    "crawl_priority": 80,
    "requires_js": false
  },
  {
    "name": "Bajaj Finance",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://www.bajajfinserv.in",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Tata Capital",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://www.tatacapital.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Shriram Finance",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://www.shriramfinance.in",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Mahindra Finance",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://www.mahindrafinance.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Muthoot Finance",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://www.muthootfinance.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Manappuram Finance",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://www.manappuram.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "L&T Finance",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://www.ltfinance.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Aditya Birla Finance",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://www.adityabirlacapital.com",
    "crawl_priority": 100,
    "requires_js": false
  },
  {
    "name": "Poonawalla Fincorp",
    "category": "nbfcs",
    "institution_type": "nbfc",
    "homepage_url": "https://poonawallafincorp.com",
    "crawl_priority": 100
  },
  {
    "name": "Navi",
    "category": "digital_lenders",
    "institution_type": "digital_lender",
    "homepage_url": "https://navi.com",
    "crawl_priority": 95,
    "requires_js": true
  },
  {
    "name": "MoneyView",
    "category": "digital_lenders",
    "institution_type": "digital_lender",
    "homepage_url": "https://moneyview.in",
    "crawl_priority": 95,
    "requires_js": false
  },
  {
    "name": "KreditBee",
    "category": "digital_lenders",
    "institution_type": "digital_lender",
    "homepage_url": "https://www.kreditbee.in",
    "crawl_priority": 95,
    "requires_js": false
  },
  {
    "name": "CASHe",
    "category": "digital_lenders",
    "institution_type": "digital_lender",
    "homepage_url": "https://www.cashe.co.in",
    "crawl_priority": 95,
    "requires_js": false
  },
  {
    "name": "PaySense",
    "category": "digital_lenders",
    "institution_type": "digital_lender",
    "homepage_url": "https://www.gopaysense.com",
    "crawl_priority": 95,
    "requires_js": false
  }
]
```

---

# File: crawler/document_detector.py

## Purpose
Rule-based document classifier used by the spider and pipeline to decide whether page text, anchor text, or URLs look like loan documents.

## Code

```python
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

try:
    from rapidfuzz import fuzz
except Exception:  # pragma: no cover - exercised only when optional dep is absent.
    from difflib import SequenceMatcher

    class _FallbackFuzz:
        @staticmethod
        def partial_ratio(left: str, right: str) -> float:
            if not left or not right:
                return 0.0
            if left in right:
                return 100.0
            window = max(len(left) * 3, len(left) + 25)
            best = 0.0
            for idx in range(0, max(len(right) - len(left), 1), max(len(left), 1)):
                candidate = right[idx : idx + window]
                best = max(best, SequenceMatcher(None, left, candidate).ratio() * 100)
            return best

    fuzz = _FallbackFuzz()


@dataclass(frozen=True)
class DocumentDetection:
    document_type: str | None
    confidence: float
    matched_terms: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return {
            "document_type": self.document_type,
            "confidence": round(self.confidence, 4),
            "matched_terms": list(self.matched_terms),
        }


DOCUMENT_RULES: dict[str, dict[str, Iterable[str]]] = {
    "KFS": {
        "keywords": (
            "key fact statement",
            "key facts statement",
            "key fact sheet",
            "key facts sheet",
            "kfs",
        ),
        "patterns": (r"\bkey\s+facts?\s+(?:statement|sheet)\b", r"\bkfs\b"),
    },
    "MITC": {
        "keywords": (
            "mitc",
            "most important terms",
            "most important terms and conditions",
        ),
        "patterns": (r"\bmitc\b", r"\bmost\s+important\s+terms(?:\s+and\s+conditions)?\b"),
    },
    "LOAN_AGREEMENT": {
        "keywords": (
            "loan agreement",
            "facility agreement",
            "credit facility agreement",
            "loan document",
            "loan terms",
        ),
        "patterns": (r"\b(?:loan|facility|credit facility)\s+agreement\b",),
    },
    "SCHEDULE_OF_CHARGES": {
        "keywords": (
            "schedule of charges",
            "fees and charges",
            "charges schedule",
            "service charges",
            "tariff sheet",
        ),
        "patterns": (r"\bschedule\s+of\s+charges\b", r"\bfees?\s+and\s+charges\b"),
    },
    "FAIR_PRACTICES_CODE": {
        "keywords": (
            "fair practices code",
            "fair practice code",
            "fpc",
        ),
        "patterns": (r"\bfair\s+practices?\s+code\b", r"\bfpc\b"),
    },
    "RECOVERY_POLICY": {
        "keywords": (
            "recovery policy",
            "collection policy",
            "debt recovery policy",
            "recovery agents",
        ),
        "patterns": (r"\b(?:debt\s+)?recovery\s+policy\b", r"\bcollection\s+policy\b"),
    },
    "DIGITAL_LENDING_DISCLOSURE": {
        "keywords": (
            "digital lending disclosure",
            "digital lending guidelines",
            "dlp disclosure",
            "lsp disclosure",
            "regulated entity disclosure",
        ),
        "patterns": (r"\bdigital\s+lending\s+(?:disclosure|guidelines?)\b",),
    },
    "GRIEVANCE_REDRESSAL_POLICY": {
        "keywords": (
            "grievance redressal policy",
            "grievance redressal mechanism",
            "complaint redressal",
            "ombudsman",
        ),
        "patterns": (r"\bgrievance\s+redressal\s+(?:policy|mechanism)\b",),
    },
    "PRIVACY_POLICY": {
        "keywords": (
            "privacy policy",
            "data privacy policy",
            "personal information policy",
        ),
        "patterns": (r"\bprivacy\s+policy\b",),
    },
    "TERMS_AND_CONDITIONS": {
        "keywords": (
            "terms and conditions",
            "terms & conditions",
            "general terms",
            "standard terms",
        ),
        "patterns": (r"\bterms\s+(?:and|&)\s+conditions\b",),
    },
}


def _compact_text(*parts: str | None) -> str:
    text = " ".join(part or "" for part in parts)
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.lower().strip()


def detect_document_with_confidence(
    text: str | None,
    url: str | None = None,
    title: str | None = None,
    min_confidence: float = 0.58,
) -> DocumentDetection:
    """Return the best document type and confidence using regex, exact, and fuzzy rules."""
    haystack = _compact_text(url, title, text)
    if not haystack:
        return DocumentDetection(None, 0.0)

    haystack_for_fuzzy = haystack[:75000]
    best = DocumentDetection(None, 0.0)

    for doc_type, rules in DOCUMENT_RULES.items():
        matched_terms: list[str] = []
        score = 0.0

        for pattern in rules["patterns"]:
            if re.search(pattern, haystack):
                matched_terms.append(pattern)
                score = max(score, 0.96)

        for keyword in rules["keywords"]:
            normalized_keyword = _compact_text(keyword)
            if re.search(rf"\b{re.escape(normalized_keyword)}\b", haystack):
                matched_terms.append(keyword)
                keyword_score = 0.9 if len(normalized_keyword) > 4 else 0.78
                score = max(score, keyword_score)
            else:
                fuzzy_score = fuzz.partial_ratio(normalized_keyword, haystack_for_fuzzy) / 100.0
                if fuzzy_score >= 0.86:
                    matched_terms.append(keyword)
                    score = max(score, fuzzy_score * 0.84)

        if score > best.confidence:
            best = DocumentDetection(doc_type, score, tuple(dict.fromkeys(matched_terms)))

    if best.confidence < min_confidence:
        return DocumentDetection(None, best.confidence, best.matched_terms)
    return best


def detect_document(text: str | None, url: str | None = None) -> str | None:
    """Backward-compatible helper returning only the document type."""
    return detect_document_with_confidence(text=text, url=url).document_type
```

---

# File: crawler/dupefilters.py

## Purpose
Scrapy duplicate filter that fingerprints requests by method and normalized URL.

## Code

```python
import logging
from scrapy.dupefilters import BaseDupeFilter
from typing import Optional
from .utils import normalize_url


class NormalizedDupeFilter(BaseDupeFilter):
    def __init__(self, path: Optional[str] = None, debug: bool = False):
        super().__init__(path, debug)
        self.fingerprints = set()
        self.logger = logging.getLogger(self.__class__.__name__)

    @classmethod
    def from_settings(cls, settings):
        return cls()

    def request_seen(self, request):
        # build a fingerprint based on normalized URL + method
        normalized = normalize_url(request.url)
        fp = f"{request.method}:{normalized}"
        if fp in self.fingerprints:
            return True
        self.fingerprints.add(fp)
        return False

    def open(self):
        pass

    def close(self, reason: str = ""):
        pass

    def log(self, request, reason: str = ""):
        if self.debug:
            self.logger.debug(f"Filtered duplicate request: {request} ({reason})")
```

---

# File: crawler/scrapy_settings.py

## Purpose
Central Scrapy settings including depth, concurrency, Playwright handlers, robots policy, duplicate filter, and pipeline configuration.

## Code

```python
SCRAPY_SETTINGS = {
    "TWISTED_REACTOR": "twisted.internet.asyncioreactor.AsyncioSelectorReactor",
    "USER_AGENT": "loan-crawler/1.0 (+https://example.com)",
    "ROBOTSTXT_OBEY": True,
    "DOWNLOAD_DELAY": 1.0,
    "CONCURRENT_REQUESTS_PER_DOMAIN": 4,
    "CONCURRENT_REQUESTS": 16,
    "RETRY_TIMES": 3,
    "AUTOTHROTTLE_ENABLED": True,
    "AUTOTHROTTLE_START_DELAY": 0.5,
    "AUTOTHROTTLE_MAX_DELAY": 60.0,
    "AUTOTHROTTLE_TARGET_CONCURRENCY": 1.0,
    "DEPTH_LIMIT": 6,
    "DEPTH_PRIORITY": 1,
    "CLOSESPIDER_PAGECOUNT": 5000,
    "REDIRECT_ENABLED": True,
    "COOKIES_ENABLED": False,
    "REQUEST_FINGERPRINTER_IMPLEMENTATION": "2.7",
    "DOWNLOAD_HANDLERS": {
        "http": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
        "https": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
    },
    "PLAYWRIGHT_LAUNCH_OPTIONS": {"headless": True},
    "PLAYWRIGHT_BROWSER_TYPE": "chromium",
    "PLAYWRIGHT_DEFAULT_NAVIGATION_TIMEOUT": 30000,
    "DUPEFILTER_CLASS": "crawler.dupefilters.NormalizedDupeFilter",
    "ITEM_PIPELINES": {
        "crawler.pipelines.DocumentPipeline": 300,
    },
    "LOG_LEVEL": "INFO",
}
```

---

# File: crawler/pipelines.py

## Purpose
Scrapy item pipeline that defines how emitted discovery/PDF items are persisted, downloaded, extracted, classified, risk-scored, and indexed.

## Code

```python
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict

from sqlalchemy import func
from sqlalchemy.orm import Session

from crawler.clauses.engine import extract_clauses
from crawler.classifier import classify_document, classify_primary_product
from crawler.config import registry_by_domain
from crawler.document_detector import detect_document_with_confidence
from crawler.downloader import download_file
from crawler.extractor import extract_pdf
from crawler.fingerprint import file_sha256, text_fingerprint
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
)

RAW_DIR = Path("storage/raw")
RAW_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)


class DocumentPipeline:
    """Download, version, extract, classify, and persist discovered loan documents."""

    def open_spider(self, spider):
        self.db: Session = db_session.SessionLocal()
        self.registry = registry_by_domain()
        try:
            # set a simple gauge for known institutions
            count = int(self.db.query(func.count(models.Institution.id)).scalar() or 0)
            set_institutions_count(count)
        except Exception:
            pass

    def close_spider(self, spider):
        self.db.close()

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

        classifications = classify_document(text_for_analysis)
        primary = classify_primary_product(text_for_analysis)
        if primary:
            document.product_type = primary["product"]
            document.product_confidence = primary["confidence"]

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
            mime_type=download.content_type,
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
```

---

# File: tests/test_document_detector.py

## Purpose
Tests for document detection rules and confidence behavior.

## Code

```python
from crawler.document_detector import detect_document, detect_document_with_confidence


def test_detect_kfs():
    text = "This is a Key Fact Statement for personal loans"
    assert detect_document(text) == "KFS"


def test_detect_mitc_from_url_and_anchor():
    result = detect_document_with_confidence(
        "Most Important Terms and Conditions",
        url="https://example.com/docs/mitc-personal-loan.pdf",
    )
    assert result.document_type == "MITC"
    assert result.confidence >= 0.75


def test_detect_none():
    text = "Welcome to our bank homepage"
    assert detect_document(text) is None


def test_detect_recovery_policy():
    assert detect_document("Debt Recovery Policy and collection process") == "RECOVERY_POLICY"
```

---

# File: tests/test_playwright_routing.py

## Purpose
Tests for DiscoverySpider domain matching and Playwright metadata routing.

## Code

```python
import types
from urllib.parse import urlparse

import pytest

scrapy = pytest.importorskip("scrapy")

from crawler.spiders.discovery_spider import DiscoverySpider
from crawler.config import InstitutionConfig


class FakeLink:
    def __init__(self, href, text):
        self.attrib = {"href": href}
        self._text = text

    def css(self, selector):
        if selector == "::text":
            return types.SimpleNamespace(getall=lambda: [self._text])
        return []


class FakeResponse:
    def __init__(self, url, text, links):
        self.url = url
        self.text = text
        self._links = links

    def css(self, selector):
        if selector == "a":
            return self._links
        return []

    def urljoin(self, href):
        return href


class DummyDetection:
    def __init__(self):
        self.document_type = None
        self.confidence = 0.0
        self.matched_terms = set()


def test_playwright_meta_set_based_on_registry(monkeypatch):
    # Prepare registry mapping with one JS-required domain and one static domain
    registry = {
        "js.example.com": InstitutionConfig(
            name="JSEx", category="test", institution_type="bank", homepage_url="https://js.example.com", requires_js=True
        ),
        "static.example.com": InstitutionConfig(
            name="StaticEx", category="test", institution_type="bank", homepage_url="https://static.example.com", requires_js=False
        ),
    }

    monkeypatch.setattr("crawler.spiders.discovery_spider.registry_by_domain", lambda: registry)

    # Monkeypatch document detection used in the spider
    monkeypatch.setattr("crawler.spiders.discovery_spider.detect_document_with_confidence", lambda text, url=None: DummyDetection())

    spider = DiscoverySpider(start_url="https://js.example.com")

    links = [
        FakeLink("https://js.example.com/page1", "link1"),
        FakeLink("https://static.example.com/page2", "link2"),
    ]

    resp = FakeResponse("https://js.example.com", "", links)

    results = list(spider.parse(resp))

    # Filter only scrapy.Request instances
    requests = [r for r in results if isinstance(r, scrapy.Request)]
    urls = {r.url: r for r in requests}

    assert "https://js.example.com/page1" in urls
    assert "https://static.example.com/page2" in urls

    assert urls["https://js.example.com/page1"].meta.get("playwright") is True
    assert urls["https://static.example.com/page2"].meta.get("playwright") is None or urls["https://static.example.com/page2"].meta.get("playwright") is False


def test_domain_matching_various(monkeypatch):
    # Registry contains base domain 'navi.com' requiring JS
    registry = {
        "navi.com": InstitutionConfig(
            name="Navi", category="test", institution_type="bank", homepage_url="https://navi.com", requires_js=True
        ),
        # registry has an entry with www-prefixed key
        "www.example.com": InstitutionConfig(
            name="WEx", category="test", institution_type="bank", homepage_url="https://www.example.com", requires_js=True
        ),
    }

    monkeypatch.setattr("crawler.spiders.discovery_spider.registry_by_domain", lambda: registry)
    monkeypatch.setattr("crawler.spiders.discovery_spider.detect_document_with_confidence", lambda text, url=None: DummyDetection())

    spider = DiscoverySpider(start_url="https://navi.com")

    links = [
        FakeLink("https://www.navi.com/page1", "link1"),
        FakeLink("https://sub.navi.com/page2", "link2"),
        FakeLink("https://notnavi.com/page3", "link3"),
        FakeLink("https://example.com/page", "link4"),
    ]

    resp = FakeResponse("https://navi.com", "", links)

    results = list(spider.parse(resp))
    requests = [r for r in results if isinstance(r, scrapy.Request)]
    urls = {r.url: r for r in requests}

    assert urls["https://www.navi.com/page1"].meta.get("playwright") is True
    assert urls["https://sub.navi.com/page2"].meta.get("playwright") is True
    # notnavi.com should not match navi.com
    assert "https://notnavi.com/page3" in urls
    assert urls["https://notnavi.com/page3"].meta.get("playwright") is None or urls["https://notnavi.com/page3"].meta.get("playwright") is False
    # example.com should match registry key 'www.example.com'
    assert urls["https://example.com/page"].meta.get("playwright") is True
```

---

# File: tests/test_playwright_startup.py

## Purpose
Optional dependency/browser startup test for Playwright and Twisted asyncio reactor compatibility.

## Code

```python
import sys
import asyncio
import pytest

# Skip the test if the environment doesn't have Playwright or scrapy-playwright installed
pytest.importorskip("playwright")
pytest.importorskip("scrapy_playwright")


def test_playwright_and_asyncio_reactor():
    # Ensure SelectorEventLoop on Windows for compatibility
    if sys.platform.startswith("win"):
        try:
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        except Exception:
            pass

    # Install the asyncio reactor (must be installed before reactor usage)
    try:
        from twisted.internet import asyncioreactor

        try:
            asyncioreactor.install()
        except Exception:
            # Reactor already installed or installation failed; continue to validation
            pass
    except Exception:
        pytest.skip("Twisted asyncio reactor not available")

    # Verify reactor is asyncio-based
    try:
        from twisted.internet import reactor

        assert "asyncioreactor" in type(reactor).__module__ or "Asyncio" in type(reactor).__name__
    except Exception:
        pytest.skip("Twisted reactor not available for inspection")

    # Verify Playwright can launch a browser and fetch a simple page
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.goto("https://example.com", timeout=15000)
        assert "Example Domain" in page.title()
        browser.close()
```

---

# File: tests/test_pipeline_integration.py

## Purpose
Integration-style test for the document pipeline with an in-memory database and mocked extraction/download components.

## Code

```python
import os
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
from types import SimpleNamespace
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import crawler.pipelines as pipelines
from database import session as db_session
from database import models


def setup_in_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    db_session.engine = engine
    db_session.SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db_session.init_db()


def test_pipeline_persists_financials_and_risk(tmp_path, monkeypatch):
    setup_in_memory_db()

    # prepare fake download file path
    fake_file = tmp_path / "doc.pdf"
    fake_file.write_text("PDF_BINARY_PLACEHOLDER")

    # monkeypatch functions inside pipelines module
    monkeypatch.setattr(pipelines, "download_file", lambda url: SimpleNamespace(path=fake_file, file_size=1234, content_type="application/pdf"))

    # create a fake extraction with pages containing both clause and financial strings
    ExtractionResult = pipelines.extract_pdf.__annotations__.get('return') if hasattr(pipelines.extract_pdf, '__annotations__') else None

    fake_pages = [
        {"page_number": 1, "text": "Interest Rate: 12%\nProcessing Fee: Rs. 1,000"},
        {"page_number": 2, "text": "Prepayment charge: Rs. 5000\nRecovery clause applies."},
    ]

    class FakeExtraction:
        def __init__(self):
            self.raw_text = "\n".join(p['text'] for p in fake_pages)
            self.page_count = len(fake_pages)
            self.pages = fake_pages
            self.extraction_method = "fake"

    monkeypatch.setattr(pipelines, "extract_pdf", lambda path: FakeExtraction())
    monkeypatch.setattr(pipelines, "ocr_pdf", lambda path: None)
    monkeypatch.setattr(pipelines, "file_sha256", lambda path: "sha-test-123")
    monkeypatch.setattr(pipelines, "text_fingerprint", lambda text: "fp-test-123")

    # stub document detection and classifiers
    monkeypatch.setattr(pipelines, "detect_document_with_confidence", lambda text, url=None: SimpleNamespace(document_type="loan_agreement", confidence=0.9, as_dict=lambda: {"document_type": "loan_agreement"}))
    monkeypatch.setattr(pipelines, "classify_document", lambda text: {})
    monkeypatch.setattr(pipelines, "classify_primary_product", lambda text: None)

    # run pipeline
    pipeline = pipelines.DocumentPipeline()
    pipeline.open_spider(None)

    item = {"pdf": "http://example.com/doc.pdf", "document_type": "loan_agreement"}
    pipeline._process_pdf_item(item)

    # assert persisted rows
    db = pipeline.db
    doc = db.query(models.Document).first()
    assert doc is not None
    version = db.query(models.DocumentVersion).filter_by(document_id=doc.id).first()
    assert version is not None

    fin_rows = db.query(models.FinancialField).filter_by(document_version_id=version.id).all()
    assert any(f.field_name == 'processing_fee' for f in fin_rows)
    assert any(f.field_name == 'prepayment_charge' or 'prepayment' in (f.field_name or '') for f in fin_rows)

    clauses = db.query(models.Clause).filter_by(document_version_id=version.id).all()
    assert len(clauses) >= 1

    risks = db.query(models.RiskAssessment).filter_by(document_version_id=version.id).all()
    assert len(risks) == 1
    r = risks[0]
    assert r.details is not None
    assert 'risk_factors' in r.details
    assert 'warnings' in r.details
    assert 'borrower_alerts' in r.details
```

---

# File: crawler/utils.py

## Purpose
Shared URL normalization, domain matching, asset/trap filtering, document URL detection, and crawl-priority helpers used by discovery and persistence.

## Code

```python
import posixpath
import re
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlparse, urlunparse

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gclid",
    "fbclid",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "_ga",
    "_gl",
    "igshid",
}

DOCUMENT_EXTENSIONS = (".pdf", ".doc", ".docx")
SKIP_EXTENSIONS = (
    ".7z",
    ".avi",
    ".css",
    ".gif",
    ".gz",
    ".ico",
    ".jpeg",
    ".jpg",
    ".js",
    ".json",
    ".mp3",
    ".mp4",
    ".png",
    ".rar",
    ".svg",
    ".tar",
    ".webp",
    ".xml",
    ".zip",
)
CALENDAR_TRAP_PATTERNS = (
    re.compile(r"/(?:19|20)\d{2}/(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])(?:/|$)"),
    re.compile(r"[?&](?:date|day|month|year|calendar)="),
    re.compile(r"/calendar(?:/|$)", re.IGNORECASE),
)


def normalize_url(url: str) -> str:
    """Normalize URLs before storage and duplicate filtering."""
    if not url:
        return url
    parsed = urlparse(url)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if netloc.endswith(":80") and scheme == "http":
        netloc = netloc[:-3]
    if netloc.endswith(":443") and scheme == "https":
        netloc = netloc[:-4]

    path = unquote(parsed.path or "/")
    path = posixpath.normpath(path)
    if not path.startswith("/"):
        path = f"/{path}"
    if parsed.path.endswith("/") and not path.endswith("/"):
        path = f"{path}/"
    path = quote(path, safe="/%:@")

    q = parse_qsl(parsed.query, keep_blank_values=True)
    q = [(k, v) for (k, v) in q if k.lower() not in TRACKING_PARAMS]
    q.sort()
    query = urlencode(q)
    normalized = urlunparse((scheme, netloc, path, parsed.params, query, ""))
    return normalized


def get_domain(url: str) -> str:
    p = urlparse(url)
    return p.netloc.lower()


def is_probably_pdf_url(url: str) -> bool:
    parsed = urlparse(url.lower())
    return parsed.path.endswith(".pdf") or "pdf" in parsed.query


def is_document_url(url: str) -> bool:
    path = urlparse(url.lower()).path
    return path.endswith(DOCUMENT_EXTENSIONS)


def is_calendar_trap(url: str) -> bool:
    normalized = normalize_url(url).lower()
    return any(pattern.search(normalized) for pattern in CALENDAR_TRAP_PATTERNS)


def should_skip_asset_url(url: str) -> bool:
    path = urlparse(url.lower()).path
    return path.endswith(SKIP_EXTENSIONS)


def same_domain(url: str, domain: str) -> bool:
    host = get_domain(url)
    return host == domain or host.endswith(f".{domain}")


def crawl_priority(url: str) -> int:
    """Higher Scrapy priority for URLs likely to expose loan disclosures."""
    lower = url.lower()
    score = 0
    high_value_terms = (
        "kfs",
        "key-fact",
        "key_fact",
        "mitc",
        "loan",
        "charges",
        "fees",
        "fair-practice",
        "fair_practice",
        "policy",
        "disclosure",
        "grievance",
        "terms",
    )
    for term in high_value_terms:
        if term in lower:
            score += 10
    if is_probably_pdf_url(lower):
        score += 100
    return score
```

---

# File: crawler/downloader.py

## Purpose
HTTP downloader for discovered documents, including PDF validation, streaming, raw storage, and download metadata.

## Code

```python
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import requests

from crawler.utils import normalize_url

RAW_DIR = Path("storage/raw")
RAW_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_HEADERS = {
    "User-Agent": "loan-crawler/1.0 (+https://example.com; document-intelligence)",
    "Accept": "application/pdf,application/octet-stream,text/html,*/*",
}


@dataclass(frozen=True)
class DownloadResult:
    url: str
    path: Path
    content_type: str | None
    file_size: int
    status_code: int


def _safe_filename(url: str, content_type: str | None = None) -> str:
    parsed = urlparse(url)
    basename = Path(parsed.path).name or "document.pdf"
    basename = re.sub(r"[^A-Za-z0-9._-]+", "_", basename)[:120].strip("._")
    if not basename:
        basename = "document.pdf"
    if "." not in basename and content_type and "pdf" in content_type.lower():
        basename = f"{basename}.pdf"
    suffix = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    stem = Path(basename).stem[:90] or "document"
    ext = Path(basename).suffix or ".pdf"
    return f"{stem}-{suffix}{ext}"


def download_file(url: str, timeout: int = 30, retries: int = 3) -> DownloadResult | None:
    normalized = normalize_url(url)
    session = requests.Session()
    last_error: Exception | None = None
    for _ in range(max(1, retries)):
        try:
            response = session.get(
                normalized,
                timeout=timeout,
                headers=DEFAULT_HEADERS,
                allow_redirects=True,
                stream=True,
            )
            response.raise_for_status()
            content_type = response.headers.get("content-type")
            filename = _safe_filename(response.url or normalized, content_type)
            path = RAW_DIR / filename
            with open(path, "wb") as handle:
                for chunk in response.iter_content(chunk_size=1024 * 512):
                    if chunk:
                        handle.write(chunk)
            return DownloadResult(
                url=normalize_url(response.url or normalized),
                path=path,
                content_type=content_type,
                file_size=path.stat().st_size,
                status_code=response.status_code,
            )
        except Exception as exc:
            last_error = exc
    print(f"download_file error for {normalized}: {last_error}")
    return None


def download_pdf(url, timeout=30):
    """Backward-compatible helper returning only the downloaded path."""
    try:
        result = download_file(url, timeout=timeout)
        return result.path if result else None
    except Exception as e:
        print(f"download_pdf error: {e}")
        return None
```

---

# File: crawler/extractor.py

## Purpose
PDF text extraction layer using PyMuPDF and pdfplumber fallback with page metadata.

## Code

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import fitz  # PyMuPDF

try:
    import pdfplumber
except Exception:  # pragma: no cover - optional dependency.
    pdfplumber = None


@dataclass(frozen=True)
class ExtractionResult:
    raw_text: str
    page_count: int
    pages: list[dict]
    extraction_method: str


def _extract_with_pymupdf(path: Path) -> ExtractionResult:
    doc = fitz.open(str(path))
    pages: list[dict] = []
    parts: list[str] = []
    for idx, page in enumerate(doc, start=1):
        page_text = page.get_text("text") or ""
        parts.append(page_text)
        pages.append(
            {
                "page_number": idx,
                "char_count": len(page_text.strip()),
                "width": page.rect.width,
                "height": page.rect.height,
                "method": "pymupdf",
                "text": page_text,
            }
        )
    return ExtractionResult("\n".join(parts), len(doc), pages, "pymupdf")


def _extract_with_pdfplumber(path: Path) -> ExtractionResult | None:
    if pdfplumber is None:
        return None
    pages: list[dict] = []
    parts: list[str] = []
    with pdfplumber.open(str(path)) as pdf:
        for idx, page in enumerate(pdf.pages, start=1):
            page_text = page.extract_text() or ""
            parts.append(page_text)
            pages.append(
                {
                    "page_number": idx,
                    "char_count": len(page_text.strip()),
                    "width": page.width,
                    "height": page.height,
                    "method": "pdfplumber",
                    "text": page_text,
                }
            )
    return ExtractionResult("\n".join(parts), len(pages), pages, "pdfplumber")


def extract_pdf(path: str | Path, fallback_threshold: int = 300) -> ExtractionResult:
    pdf_path = Path(path)
    primary = _extract_with_pymupdf(pdf_path)
    if len(primary.raw_text.strip()) >= fallback_threshold:
        return primary
    fallback = _extract_with_pdfplumber(pdf_path)
    if fallback and len(fallback.raw_text.strip()) > len(primary.raw_text.strip()):
        return fallback
    return primary


def extract_pdf_text(path):
    return extract_pdf(path).raw_text
```

---

# File: crawler/fingerprint.py

## Purpose
File SHA256 and normalized text fingerprint helpers for duplicate/version detection.

## Code

```python
from __future__ import annotations

import hashlib
import re
from pathlib import Path


def file_sha256(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def text_fingerprint(text: str | None, max_tokens: int = 5000) -> str | None:
    """Stable semantic-ish fingerprint for renamed or minimally changed documents."""
    if not text:
        return None
    tokens = re.findall(r"[a-z0-9]{3,}", text.lower())
    if not tokens:
        return None
    selected = tokens[:max_tokens]
    shingles = [" ".join(selected[idx : idx + 5]) for idx in range(max(0, len(selected) - 4))]
    if not shingles:
        shingles = selected
    unique_shingles = sorted(set(shingles))
    payload = "\n".join(unique_shingles).encode("utf-8", errors="ignore")
    return hashlib.sha256(payload).hexdigest()
```

---

# File: crawler/ocr.py

## Purpose
OCR fallback layer using PaddleOCR when available and Tesseract/PyMuPDF image rendering as fallback.

## Code

```python
import io
from pathlib import Path
from typing import Optional
import threading

try:
    from paddleocr import PaddleOCR
    _PADDLE_AVAILABLE = True
except Exception:
    PaddleOCR = None
    _PADDLE_AVAILABLE = False

try:
    import pytesseract
    _TESSERACT_AVAILABLE = True
except Exception:
    pytesseract = None
    _TESSERACT_AVAILABLE = False

import fitz  # PyMuPDF

# Cached PaddleOCR instance and lock for thread-safe lazy init
_paddle_ocr_instance = None
_paddle_ocr_lock = threading.Lock()


def get_paddle_ocr():
    """Return a singleton PaddleOCR instance (lazy, thread-safe).

    Returns None if PaddleOCR is not available or instantiation fails.
    """
    global _paddle_ocr_instance
    if not _PADDLE_AVAILABLE:
        return None

    if _paddle_ocr_instance is None:
        with _paddle_ocr_lock:
            if _paddle_ocr_instance is None:
                try:
                    _paddle_ocr_instance = PaddleOCR(use_angle_cls=False, lang="en")
                except Exception:
                    _paddle_ocr_instance = None
    return _paddle_ocr_instance


def ocr_pdf(path: Path) -> Optional[str]:
    """OCR a PDF file. Prefer PaddleOCR (singleton) if available, fall back to Tesseract."""
    text_parts = []
    doc = fitz.open(str(path))
    try:
        ocr = get_paddle_ocr()
        if ocr is not None:
            from PIL import Image
            import numpy as np

            for page in doc:
                pix = page.get_pixmap(dpi=200)
                image = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
                try:
                    results = ocr.ocr(np.array(image), cls=False)
                    page_text = []
                    for line in results:
                        for seg in line:
                            if isinstance(seg, list) and len(seg) >= 2:
                                page_text.append(seg[1][0])
                    text_parts.append("\n".join(page_text))
                finally:
                    close_fn = getattr(image, "close", None)
                    if callable(close_fn):
                        try:
                            close_fn()
                        except Exception:
                            pass
            return "\n\n".join(text_parts)

        if _TESSERACT_AVAILABLE:
            from PIL import Image
            for page in doc:
                pix = page.get_pixmap(dpi=200)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                try:
                    page_text = pytesseract.image_to_string(img)
                    text_parts.append(page_text)
                finally:
                    close_fn = getattr(img, "close", None)
                    if callable(close_fn):
                        try:
                            close_fn()
                        except Exception:
                            pass
            return "\n\n".join(text_parts)

        return None
    finally:
        # Ensure the PyMuPDF document is closed if the object supports it.
        try:
            close_fn = getattr(doc, "close", None)
            if callable(close_fn):
                close_fn()
        except Exception:
            pass
```

---

# File: crawler/structured_logging.py

## Purpose
Structured crawler logging into database crawl_logs and local log files.

## Code

```python
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from database import models

LOG_DIR = Path("storage/logs")
LOG_DIR.mkdir(parents=True, exist_ok=True)


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "message": record.getMessage(),
            "component": getattr(record, "component", record.name),
        }
        details = getattr(record, "details", None)
        if details is not None:
            payload["details"] = details
        return json.dumps(payload, ensure_ascii=True, default=str)


def get_logger(name: str = "loan_crawler") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = logging.FileHandler(LOG_DIR / "crawler.jsonl", encoding="utf-8")
    handler.setFormatter(JsonLineFormatter())
    logger.addHandler(handler)
    stream = logging.StreamHandler()
    stream.setFormatter(JsonLineFormatter())
    logger.addHandler(stream)
    return logger


def log_event(
    db: Session | None,
    event_type: str,
    message: str,
    *,
    crawl_job_id: int | None = None,
    severity: str = "INFO",
    component: str = "crawler",
    details: dict[str, Any] | None = None,
) -> None:
    logger = get_logger(component)
    logger.log(
        getattr(logging, severity.upper(), logging.INFO),
        message,
        extra={"component": component, "details": details or {}},
    )
    if db is None:
        return
    db.add(
        models.CrawlLog(
            crawl_job_id=crawl_job_id,
            event_type=event_type,
            severity=severity.upper(),
            component=component,
            message=message,
            details=details or {},
        )
    )
    db.commit()
```

---

# File: crawler/financial/__init__.py

## Purpose
Financial extraction package initializer.

## Code

```python
from .engine import FinancialExtractor

__all__ = ["FinancialExtractor"]
```

---

# File: crawler/financial/detectors.py

## Purpose
Regex-based financial field detectors for rates, fees, penalties, amounts, and repayment terms.

## Code

```python
import re
from typing import Dict, List

# Each detector returns list of matches: (field_name, value, unit, confidence, matched_text)

# Numeric pattern: supports 1000, 1,000 and decimals
_NUM_RE = r"(?:[0-9]{1,3}(?:[,\s][0-9]{3})+|[0-9]+(?:\.[0-9]+)?)"
# Capture currency (optional) and amount as named groups
_MONEY_RE = r"(?P<cur>Rs\.?|INR|USD|EUR|€|£|GBP|\$|₹)?\s*(?P<amt>" + _NUM_RE + r")"
# Percent with textual variants and optional p.a. suffixes
_PERCENT_RE = r"(?P<val>[0-9]{1,3}(?:\.[0-9]+)?)\s*(?:%|percent|per\s+cent)(?:\s*(?:p\.a\.|per annum|pa))?"


def _clean_num(s: str) -> str:
    return s.replace(',', '').replace(' ', '').strip()


def _parse_numeric(s: str):
    """Parse numeric strings like '1,000' or '1000.50' to float. Returns None on failure."""
    try:
        return float(_clean_num(s))
    except Exception:
        return None


def _map_currency_symbol(cur: str):
    if not cur:
        return None
    c = cur.strip().lower()
    if c in {'rs', 'rs.' , '₹', 'inr'}:
        return 'INR'
    if c in {'$', 'usd'}:
        return 'USD'
    if c in {'€', 'eur'}:
        return 'EUR'
    if c in {'£', 'gbp'}:
        return 'GBP'
    return None


def detect_interest(text: str) -> List[Dict]:
    patterns = [
        r"\binterest\s+rate(?:\s+of)?[:\s]*" + _PERCENT_RE,
        r"\brate\s+of\s+interest(?:\s+of)?[:\s]*" + _PERCENT_RE,
        r"\broi(?:[:\s]+|\s+of\s+)" + _PERCENT_RE,
    ]
    return _find_percent_patterns(text, patterns, 'interest_rate')


def detect_apr(text: str) -> List[Dict]:
    patterns = [r"\bapr(?:[:\s]+|\s+of\s+)" + _PERCENT_RE, r"\bannual\s+percentage\s+rate(?:[:\s]+|\s+of\s+)" + _PERCENT_RE]
    return _find_percent_patterns(text, patterns, 'apr')


def detect_processing_fee(text: str) -> List[Dict]:
    patterns = [r"\bprocessing\s+fee(?:\s+of)?[:\s]*" + _MONEY_RE, r"\bprocessing\s+charges?(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'processing_fee')


def detect_foreclosure_charge(text: str) -> List[Dict]:
    patterns = [r"\bforeclosure(?:\s+(?:charge|fee|penalty))?(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'foreclosure_charge')


def detect_prepayment_charge(text: str) -> List[Dict]:
    patterns = [r"\bpre-?payment(?:\s+(?:charge|fee|penalty))?(?:\s+of)?[:\s]*" + _MONEY_RE, r"\bprepay(?:ment)?\s+penalty(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'prepayment_charge')


def detect_penal_interest(text: str) -> List[Dict]:
    patterns = [r"\bpenal\s+interest(?:[:\s]+|\s+of\s+)" + _PERCENT_RE, r"\bpenalty\s+interest(?:[:\s]+|\s+of\s+)" + _PERCENT_RE]
    return _find_percent_patterns(text, patterns, 'penal_interest')


def detect_bounce_charge(text: str) -> List[Dict]:
    patterns = [r"\bbounce(?:\s+(?:charge|fee|penalty))?(?:\s+of)?[:\s]*" + _MONEY_RE, r"\bdishonor(?:ed)?\s+fee(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'bounce_charge')


def detect_late_payment_fee(text: str) -> List[Dict]:
    patterns = [r"\blate\s+payment(?:\s+(?:fee|charge|penalty))?(?:\s+of)?[:\s]*" + _MONEY_RE, r"\blate\s+fee(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'late_payment_fee')


def detect_gst(text: str) -> List[Dict]:
    patterns = [r"\bgst(?:[:\s]+|\s+of\s+)" + _PERCENT_RE, r"\bgoods\s+and\s+services\s+tax(?:[:\s]+|\s+of\s+)" + _PERCENT_RE]
    return _find_percent_patterns(text, patterns, 'gst')


def detect_insurance(text: str) -> List[Dict]:
    patterns = [r"\binsurance\s+premium(?:\s+of)?[:\s]*" + _MONEY_RE, r"\binsurance(?:\s+premium)?(?:\s+(?:charge|premium))?(?:\s+of)?[:\s]*" + _MONEY_RE]
    return _find_money_patterns(text, patterns, 'insurance_premium')


def _find_percent_patterns(text: str, patterns: List[str], field_name: str) -> List[Dict]:
    out = []
    for p in patterns:
        for m in re.finditer(p, text, flags=re.I):
            val = None
            if m.groupdict().get('val'):
                val = m.group('val')
            else:
                # fallback to first capture
                try:
                    val = m.group(1)
                except Exception:
                    val = None
            num = None
            conf = 0.5
            if val:
                parsed = _parse_numeric(val)
                if parsed is not None:
                    num = parsed
                    conf = 0.9
            out.append({
                'field_name': field_name,
                'value': num,
                'unit': '%',
                'confidence': conf,
                'matched_text': m.group(0),
            })
    return out


def _find_money_patterns(text: str, patterns: List[str], field_name: str) -> List[Dict]:
    out = []
    for p in patterns:
        for m in re.finditer(p, text, flags=re.I):
            amt = None
            cur = None
            gd = m.groupdict()
            if gd.get('amt'):
                amt = gd.get('amt')
            else:
                try:
                    amt = m.group(1)
                except Exception:
                    amt = None
            if gd.get('cur'):
                cur = gd.get('cur')
            else:
                # try simple heuristics in matched text
                txt = m.group(0)
                cur_match = re.search(r"(rs\.?|inr|\$|usd|€|eur|£|gbp|₹)", txt, flags=re.I)
                cur = cur_match.group(1) if cur_match else None

            num = None
            conf = 0.5
            if amt:
                parsed = _parse_numeric(amt)
                if parsed is not None:
                    num = parsed
                    conf = 0.9

            unit = _map_currency_symbol(cur)

            out.append({
                'field_name': field_name,
                'value': num,
                'unit': unit,
                'confidence': conf,
                'matched_text': m.group(0),
            })
    return out


DETECTORS = [
    detect_interest,
    detect_apr,
    detect_processing_fee,
    detect_foreclosure_charge,
    detect_prepayment_charge,
    detect_penal_interest,
    detect_bounce_charge,
    detect_late_payment_fee,
    detect_gst,
    detect_insurance,
]


def run_all_detectors(text: str) -> List[Dict]:
    results = []
    for d in DETECTORS:
        results.extend(d(text))
    return results
```

---

# File: crawler/financial/engine.py

## Purpose
Financial extraction orchestrator that applies detectors to page text and normalizes output fields.

## Code

```python
from typing import Dict, List, Optional
from . import detectors
import re


class FinancialExtractor:
    """Rule-based Financial Extraction Engine V1.

    - Page-aware: prefer per-page detections and attach `source_page` when available.
    - Modular: detectors are in `detectors.py` and can be extended.
    - Confidence: detectors attach heuristic confidences; engine may boost when multiple signals.
    """

    def __init__(self):
        self.detectors = detectors.DETECTORS

    def extract_from_pages(self, pages: List[Dict]) -> List[Dict]:
        """pages: list of {page_number: int, text: str}

        Returns list of structured detections with keys: field_name, value, unit, confidence, source_page, matched_text
        """
        all_results = []

        # Per-page detections
        for p in pages:
            text = p.get('text', '') or ''
            page_no = p.get('page_number')
            # normalize soft-hyphens
            text = text.replace('\u00AD', '')
            page_results = detectors.run_all_detectors(text)
            for r in page_results:
                r['source_page'] = page_no
                all_results.append(r)

        # Full-text detections to catch cross-page items
        fulltext = '\n'.join((p.get('text') or '') for p in pages)
        # normalize soft-hyphens and hyphenation across page breaks (e.g., 'pre-\npayment' -> 'prepayment')
        fulltext = fulltext.replace('\u00AD', '')
        fulltext = re.sub(r"-\s*\n\s*", "", fulltext)
        full_results = detectors.run_all_detectors(fulltext)
        for r in full_results:
            # try to map to a page by locating matched_text (exact), then by numeric equality,
            # and lastly by currency presence. Prefer numeric+context over currency-only.
            snippet = r.get('matched_text') or ''
            assigned = False
            if snippet:
                for p in pages:
                    if snippet in (p.get('text') or ''):
                        r['source_page'] = p.get('page_number')
                        assigned = True
                        break

                # numeric-based mapping: extract a number from the snippet and compare numerically
                if not assigned:
                    numm = re.search(r"(?P<num>" + detectors._NUM_RE + r")", snippet)
                    if numm:
                        try:
                            numval = detectors._parse_numeric(numm.group('num'))
                        except Exception:
                            numval = None
                        if numval is not None:
                            for p in pages:
                                pt = p.get('text') or ''
                                for m2 in re.finditer(detectors._NUM_RE, pt):
                                    pnum = detectors._parse_numeric(m2.group(0))
                                    if pnum is not None and abs(pnum - numval) < 1e-6:
                                        r['source_page'] = p.get('page_number')
                                        assigned = True
                                        break
                                if assigned:
                                    break

                # currency+numeric fallback: find currency symbol in snippet and locate page with same symbol and a number
                if not assigned:
                    cur_match = re.search(r"(rs\.?|inr|\$|usd|€|eur|£|gbp|₹)", snippet, flags=re.I)
                    if cur_match:
                        cur_sym = cur_match.group(1)
                        for p in pages:
                            pt = p.get('text') or ''
                            if re.search(re.escape(cur_sym), pt, flags=re.I) and re.search(detectors._NUM_RE, pt):
                                r['source_page'] = p.get('page_number')
                                assigned = True
                                break

            if not assigned:
                r['source_page'] = None
            all_results.append(r)

        merged = self._merge_and_dedupe(all_results)

        # post-process confidence: if same field appears multiple times, boost confidence slightly
        counts = {}
        for m in merged:
            counts[m['field_name']] = counts.get(m['field_name'], 0) + 1
        for m in merged:
            if counts.get(m['field_name'], 0) > 1:
                m['confidence'] = min(0.99, (m.get('confidence') or 0) + 0.05)

        return merged

    def _merge_and_dedupe(self, results: List[Dict]) -> List[Dict]:
        # Keep the highest-confidence detection per (field_name, normalized value)
        out = {}

        def norm_value(v):
            if v is None:
                return None
            if isinstance(v, float) or isinstance(v, int):
                return round(float(v), 6)
            s = str(v).lower().strip()
            s = re.sub(r"\s+", " ", s)
            return s

        for r in results:
            key = (r.get('field_name'), norm_value(r.get('value')))
            cur = out.get(key)
            if cur is None or (r.get('confidence') or 0) > (cur.get('confidence') or 0):
                out[key] = r.copy()

        return list(out.values())
```

---

# File: crawler/risk/engine.py

## Purpose
Risk assessment engine combining clauses and financial fields into scores, levels, warnings, and borrower alerts.

## Code

```python
from typing import List, Dict, Any

# Clause risk mapping: (risk_level, base_score)
CLAUSE_RISK_MAPPING = {
    "INTEREST_RATE": ("CAUTION", 0.6),
    "FLOATING_INTEREST": ("CAUTION", 0.65),
    "PENAL_INTEREST": ("RISKY", 0.8),
    "EMI_RESET": ("RISKY", 0.75),
    "FORECLOSURE": ("CAUTION", 0.55),
    "PREPAYMENT": ("CAUTION", 0.5),
    "RECOVERY": ("RISKY", 0.72),
    "ASSET_SEIZURE": ("DANGEROUS", 1.0),
    "AUCTION": ("DANGEROUS", 1.0),
    "ARBITRATION": ("CAUTION", 0.4),
    "DATA_SHARING": ("RISKY", 0.7),
    "CONSENT": ("CAUTION", 0.45),
    "INSURANCE": ("CAUTION", 0.55),
    "CREDIT_REPORTING": ("CAUTION", 0.5),
    "CROSS_DEFAULT": ("RISKY", 0.82),
    "MARGIN_CALL": ("RISKY", 0.8),
    "LOAN_RECALL": ("RISKY", 0.86),
    "RECOVERY_AGENT": ("RISKY", 0.78),
    "HARASSMENT_PREVENTION": ("SAFE", 0.05),
    "GRIEVANCE_REDRESSAL": ("SAFE", 0.1),
}

LEVEL_RANK = {"SAFE": 0, "CAUTION": 1, "RISKY": 2, "DANGEROUS": 3}


def _clause_score_and_factors(clauses: List[Dict]) -> (float, List[Dict]):
    max_score = 0.0
    factors: List[Dict[str, Any]] = []
    for c in clauses or []:
        ctype = (c.get("type") or c.get("clause_type") or "").upper()
        conf = float(c.get("confidence", 1.0) or 0.0)
        mapping = CLAUSE_RISK_MAPPING.get(ctype)
        if mapping:
            level, base = mapping
            score = base * conf
            if level == "DANGEROUS" and conf >= 0.75:
                score = max(score, 0.9)
            factors.append({
                "kind": "clause",
                "name": ctype,
                "score": score,
                "risk_level": level,
                "source_page": c.get("source_page") or c.get("page"),
                "matched_text": c.get("matched_text") or c.get("text") or "",
            })
            if score > max_score:
                max_score = score
    return max_score, factors


def _financial_score_and_factors(financials: List[Dict]) -> (float, List[Dict]):
    max_score = 0.0
    factors: List[Dict[str, Any]] = []
    for f in financials or []:
        name = f.get("field_name")
        val = f.get("value")
        unit = f.get("unit")
        conf = float(f.get("confidence", 1.0) or 0.0)
        score = 0.0
        message = None

        # Penal interest (percent)
        if name == "penal_interest":
            if val is None:
                score = 0.6
                message = "Penal interest mentioned"
            else:
                # val assumed as percent
                if val >= 12:
                    score = 0.95
                elif val >= 6:
                    score = 0.8
                elif val >= 3:
                    score = 0.65
                else:
                    score = 0.45
                message = f"Penal interest {val}%" if val is not None else message

        # Foreclosure charge (absolute)
        elif name == "foreclosure_charge":
            if val is None:
                score = 0.5
                message = "Foreclosure charge mentioned"
            else:
                if val >= 100000:
                    score = 0.95
                elif val >= 25000:
                    score = 0.8
                elif val >= 5000:
                    score = 0.6
                else:
                    score = 0.4
                message = f"Foreclosure charge {val}{(' ' + unit) if unit else ''}"

        # Processing fee (absolute)
        elif name == "processing_fee":
            if val is None:
                score = 0.4
                message = "Processing fee mentioned"
            else:
                if val >= 10000:
                    score = 0.85
                elif val >= 2000:
                    score = 0.6
                elif val >= 500:
                    score = 0.45
                else:
                    score = 0.2
                message = f"Processing fee {val}{(' ' + unit) if unit else ''}"

        # Prepayment charge
        elif name == "prepayment_charge":
            if val is None:
                score = 0.45
                message = "Prepayment charge mentioned"
            else:
                if unit == '%':
                    if val >= 5:
                        score = 0.9
                    elif val >= 2:
                        score = 0.7
                    else:
                        score = 0.45
                else:
                    if val >= 10000:
                        score = 0.8
                    elif val >= 2000:
                        score = 0.6
                    else:
                        score = 0.4
                message = f"Prepayment charge {val}{(' ' + unit) if unit else ''}"

        # Late payment fee
        elif name == "late_payment_fee":
            if val is None:
                score = 0.5
                message = "Late payment fee mentioned"
            else:
                if val >= 10000:
                    score = 0.85
                elif val >= 2000:
                    score = 0.6
                else:
                    score = 0.45
                message = f"Late payment fee {val}{(' ' + unit) if unit else ''}"

        # Insurance premium
        elif name == "insurance_premium":
            score = 0.7 if val else 0.6
            message = f"Insurance premium {val}{(' ' + unit) if unit else ''}" if val else "Insurance mentioned"

        # Penal / bounce / other fees
        elif name in {"bounce_charge", "documentation_charges", "stamp_duty", "hidden_charges"}:
            if val is None:
                score = 0.45
            else:
                if val >= 5000:
                    score = 0.7
                else:
                    score = 0.45
            message = f"{name.replace('_', ' ').title()} {val}{(' ' + unit) if unit else ''}"

        # Interest rate / APR
        elif name in {"interest_rate", "apr"}:
            if val is None:
                score = 0.3
            else:
                if val >= 20:
                    score = 0.9
                elif val >= 15:
                    score = 0.75
                elif val >= 10:
                    score = 0.55
                else:
                    score = 0.3
            message = f"{name.upper()} {val}{('%' if unit=='%' else '') if val is not None else ''}"

        else:
            # Unknown financial field: low default score if mentioned
            score = 0.35
            message = f"{name} mentioned"

        # adjust by detector confidence
        score = min(0.99, score * (conf or 1.0))
        factors.append({
            "kind": "financial",
            "name": name,
            "value": val,
            "unit": unit,
            "score": score,
            "matched_text": f.get("matched_text"),
        })
        if score > max_score:
            max_score = score

    return max_score, factors


def assess_risk(clauses: List[Dict], financials: List[Dict] | None = None) -> Dict:
    """Assess risk combining clause detections and financial extractions.

    Returns a dict with legacy keys `level`, `score`, `rationale` and extended keys:
    `overall_risk_score` (0..1), `risk_level`, `warnings`, `borrower_alerts`, `risk_factors`.
    """
    clause_max, clause_factors = _clause_score_and_factors(clauses or [])
    fin_max, fin_factors = _financial_score_and_factors(financials or [])

    # Combine conservatively: take the maximum of clause and financial severity
    overall_score = max(clause_max, fin_max)

    # Map overall score to level
    if overall_score >= 0.9:
        level = "DANGEROUS"
    elif overall_score >= 0.75:
        level = "RISKY"
    elif overall_score >= 0.5:
        level = "CAUTION"
    else:
        level = "SAFE"

    # Build human-readable warnings and borrower alerts
    warnings: List[str] = []
    borrower_alerts: List[str] = []
    risk_factors = clause_factors + fin_factors

    for f in risk_factors:
        if f.get("score", 0) >= 0.75:
            warnings.append(f"High risk: {f.get('name')} ({f.get('score'):.2f})")
            borrower_alerts.append(f"{f.get('name').replace('_', ' ').title()} may materially increase cost or risk.")
        elif f.get("score", 0) >= 0.6:
            warnings.append(f"Medium risk: {f.get('name')} ({f.get('score'):.2f})")

    rationale_parts = [f"{f.get('kind')}:{f.get('name')}={f.get('score'):.2f}" for f in risk_factors]
    rationale = "; ".join(rationale_parts) if rationale_parts else "No risk factors detected."

    # legacy keys for compatibility
    legacy_level = level
    legacy_score = overall_score

    return {
        "level": legacy_level,
        "score": legacy_score,
        "rationale": rationale,
        "overall_risk_score": overall_score,
        "risk_level": level,
        "warnings": warnings,
        "borrower_alerts": borrower_alerts,
        "risk_factors": risk_factors,
    }
```

---

# File: crawler/spiders/nbfc_spider.py

## Purpose
NBFC spider specialization of the shared discovery spider.

## Code

```python
from crawler.spiders.discovery_spider import DiscoverySpider


class NBFCSpider(DiscoverySpider):
    name = "nbfc_spider"
```

---

# File: crawler/clauses/README.md

## Purpose
Documentation for the clause extraction subsystem.

## Code

```markdown
Clause Extraction Engine V1

Usage (quick):

from crawler.clauses.engine import ClauseExtractor, extract_clauses

# Extract from full text
clauses = extract_clauses(text=full_text)

# Extract using page metadata returned by extractor.extract_pdf
clauses = extract_clauses(pages=extraction.pages)

Output per clause includes: `clause_type`, `confidence`, `matched_text`, `source_page`, `risk_level`, and legacy keys `type`, `text`, `page` for compatibility.
```

---

# File: database/__init__.py

## Purpose
Database package initializer.

## Code

```python
# Database package for loan_crawler
```

---

# File: database/models.py

## Purpose
SQLAlchemy ORM models for institutions, documents, versions, extracted text, clauses, financial fields, risks, crawl jobs, and logs.

## Code

```python
from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy.sql import func

Base = declarative_base()


class TimestampMixin:
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Institution(TimestampMixin, Base):
    __tablename__ = "institutions"
    __table_args__ = (
        Index("ix_institutions_category", "category"),
        Index("ix_institutions_active_priority", "active", "crawl_priority"),
    )

    id = Column(Integer, primary_key=True)
    name = Column(String(255), nullable=False, index=True)
    category = Column(String(100), nullable=False)
    institution_type = Column(String(100), nullable=False, index=True)
    domain = Column(String(512), nullable=False, unique=True, index=True)
    homepage_url = Column(Text, nullable=False)
    country = Column(String(8), nullable=False, default="IN", index=True)
    active = Column(Boolean, nullable=False, default=True, index=True)
    crawl_priority = Column(Integer, nullable=False, default=100)
    config = Column(JSON, nullable=True)

    documents = relationship("Document", back_populates="institution")
    crawl_jobs = relationship("CrawlJob", back_populates="institution")


class Document(TimestampMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_institution_type", "institution_id", "document_type"),
        Index("ix_documents_product_type", "product_type"),
        Index("ix_documents_status", "status"),
        UniqueConstraint("normalized_url", name="uq_documents_normalized_url"),
    )

    id = Column(Integer, primary_key=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True)
    url = Column(Text, nullable=False, unique=True)
    normalized_url = Column(Text, nullable=False)
    source_url = Column(Text, nullable=True)
    source_page_url = Column(Text, nullable=True)
    document_type = Column(String(100), nullable=True, index=True)
    document_type_confidence = Column(Float, nullable=True)
    product_type = Column(String(100), nullable=True)
    product_confidence = Column(Float, nullable=True)
    discovery_score = Column(Float, nullable=True)
    status = Column(String(32), nullable=False, default="discovered")
    downloaded = Column(Boolean, nullable=False, default=False)
    current_version_id = Column(
        Integer,
        ForeignKey(
            "document_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_documents_current_version_id",
        ),
        nullable=True,
    )

    institution = relationship("Institution", back_populates="documents")
    versions = relationship(
        "DocumentVersion",
        foreign_keys="DocumentVersion.document_id",
        back_populates="document",
        cascade="all, delete-orphan",
    )
    current_version = relationship("DocumentVersion", foreign_keys=[current_version_id], post_update=True)


class DocumentVersion(TimestampMixin, Base):
    __tablename__ = "document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "sha256", name="uq_document_versions_document_sha256"),
        Index("ix_document_versions_sha256", "sha256"),
        Index("ix_document_versions_fingerprint", "fingerprint"),
        Index("ix_document_versions_duplicate_of", "duplicate_of_version_id"),
    )

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    sha256 = Column(String(128), nullable=False)
    fingerprint = Column(String(128), nullable=True)
    duplicate_of_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True)
    version_number = Column(Integer, nullable=False, default=1)
    source_file_name = Column(String(255), nullable=True)
    file_path = Column(Text, nullable=False)
    file_size = Column(Integer, nullable=True)
    page_count = Column(Integer, nullable=True)
    mime_type = Column(String(255), nullable=True)
    is_current = Column(Boolean, nullable=False, default=True, index=True)
    extracted = Column(Boolean, nullable=False, default=False)
    ocr_performed = Column(Boolean, nullable=False, default=False)

    document = relationship("Document", foreign_keys=[document_id], back_populates="versions")
    duplicate_of = relationship("DocumentVersion", remote_side=[id])
    extracted_texts = relationship("ExtractedText", back_populates="version", cascade="all, delete-orphan")
    clauses = relationship("Clause", back_populates="version", cascade="all, delete-orphan")
    risk_assessments = relationship("RiskAssessment", back_populates="version", cascade="all, delete-orphan")
    financial_fields = relationship("FinancialField", back_populates="version", cascade="all, delete-orphan")


class ExtractedText(TimestampMixin, Base):
    __tablename__ = "extracted_text"
    __table_args__ = (
        UniqueConstraint("document_version_id", name="uq_extracted_text_document_version"),
        Index("ix_extracted_text_fingerprint", "text_fingerprint"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    raw_text = Column(Text, nullable=True)
    ocr_text = Column(Text, nullable=True)
    text_fingerprint = Column(String(128), nullable=True)
    extraction_method = Column(String(64), nullable=True)
    page_metadata = Column("metadata", JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="extracted_texts")


class Clause(TimestampMixin, Base):
    __tablename__ = "clauses"
    __table_args__ = (
        Index("ix_clauses_type_confidence", "clause_type", "confidence"),
        Index("ix_clauses_document_version_type", "document_version_id", "clause_type"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    clause_type = Column(String(128), nullable=False, index=True)
    matched_text = Column(Text, nullable=False)
    confidence = Column(Float, nullable=True)
    page_number = Column(Integer, nullable=True)
    extras = Column(JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="clauses")


class FinancialField(TimestampMixin, Base):
    __tablename__ = "financial_fields"
    __table_args__ = (
        Index("ix_financial_fields_document_version", "document_version_id"),
        Index("ix_financial_fields_name", "field_name"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    field_name = Column(String(128), nullable=False, index=True)
    value = Column(Float, nullable=True)
    unit = Column(String(32), nullable=True)
    confidence = Column(Float, nullable=True)
    matched_text = Column(Text, nullable=True)
    page_number = Column(Integer, nullable=True)
    extras = Column(JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="financial_fields")


class RiskAssessment(TimestampMixin, Base):
    __tablename__ = "risk_assessments"
    __table_args__ = (
        Index("ix_risk_assessments_level_score", "risk_level", "score"),
    )

    id = Column(Integer, primary_key=True)
    document_version_id = Column(Integer, ForeignKey("document_versions.id", ondelete="CASCADE"), nullable=False, index=True)
    risk_level = Column(String(32), nullable=False, index=True)
    score = Column(Float, nullable=True)
    rationale = Column(Text, nullable=True)
    details = Column(JSON, nullable=True)

    version = relationship("DocumentVersion", back_populates="risk_assessments")


class CrawlJob(TimestampMixin, Base):
    __tablename__ = "crawl_jobs"
    __table_args__ = (
        Index("ix_crawl_jobs_status_started", "status", "started_at"),
        Index("ix_crawl_jobs_institution_status", "institution_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    institution_id = Column(Integer, ForeignKey("institutions.id", ondelete="SET NULL"), nullable=True, index=True)
    start_url = Column(Text, nullable=True)
    status = Column(String(32), nullable=False, default="pending", index=True)
    pages_crawled = Column(Integer, nullable=False, default=0)
    documents_found = Column(Integer, nullable=False, default=0)
    request = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)

    institution = relationship("Institution", back_populates="crawl_jobs")
    logs = relationship("CrawlLog", back_populates="crawl_job", cascade="all, delete-orphan")


class CrawlLog(Base):
    __tablename__ = "crawl_logs"
    __table_args__ = (
        Index("ix_crawl_logs_job_event", "crawl_job_id", "event_type"),
        Index("ix_crawl_logs_created", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    crawl_job_id = Column(Integer, ForeignKey("crawl_jobs.id", ondelete="CASCADE"), nullable=True, index=True)
    event_type = Column(String(64), nullable=False, index=True)
    severity = Column(String(16), nullable=False, default="INFO", index=True)
    component = Column(String(64), nullable=False, default="crawler", index=True)
    message = Column(Text, nullable=True)
    details = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    crawl_job = relationship("CrawlJob", back_populates="logs")
```

---

# File: database/schema.sql

## Purpose
Standalone SQL schema for the project database.

## Code

```sql
CREATE TABLE institutions (
    id SERIAL PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    category VARCHAR(100) NOT NULL,
    institution_type VARCHAR(100) NOT NULL,
    domain VARCHAR(512) NOT NULL UNIQUE,
    homepage_url TEXT NOT NULL,
    country VARCHAR(8) NOT NULL DEFAULT 'IN',
    active BOOLEAN NOT NULL DEFAULT TRUE,
    crawl_priority INTEGER NOT NULL DEFAULT 100,
    config JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE documents (
    id SERIAL PRIMARY KEY,
    institution_id INTEGER REFERENCES institutions(id) ON DELETE SET NULL,
    url TEXT NOT NULL UNIQUE,
    normalized_url TEXT NOT NULL UNIQUE,
    source_url TEXT,
    source_page_url TEXT,
    document_type VARCHAR(100),
    document_type_confidence DOUBLE PRECISION,
    product_type VARCHAR(100),
    product_confidence DOUBLE PRECISION,
    discovery_score DOUBLE PRECISION,
    status VARCHAR(32) NOT NULL DEFAULT 'discovered',
    downloaded BOOLEAN NOT NULL DEFAULT FALSE,
    current_version_id INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE document_versions (
    id SERIAL PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    sha256 VARCHAR(128) NOT NULL,
    fingerprint VARCHAR(128),
    duplicate_of_version_id INTEGER REFERENCES document_versions(id) ON DELETE SET NULL,
    version_number INTEGER NOT NULL DEFAULT 1,
    source_file_name VARCHAR(255),
    file_path TEXT NOT NULL,
    file_size INTEGER,
    page_count INTEGER,
    mime_type VARCHAR(255),
    is_current BOOLEAN NOT NULL DEFAULT TRUE,
    extracted BOOLEAN NOT NULL DEFAULT FALSE,
    ocr_performed BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_document_versions_document_sha256 UNIQUE(document_id, sha256)
);

ALTER TABLE documents
    ADD CONSTRAINT fk_documents_current_version_id
    FOREIGN KEY (current_version_id) REFERENCES document_versions(id) ON DELETE SET NULL;

CREATE TABLE extracted_text (
    id SERIAL PRIMARY KEY,
    document_version_id INTEGER NOT NULL UNIQUE REFERENCES document_versions(id) ON DELETE CASCADE,
    raw_text TEXT,
    ocr_text TEXT,
    text_fingerprint VARCHAR(128),
    extraction_method VARCHAR(64),
    metadata JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE clauses (
    id SERIAL PRIMARY KEY,
    document_version_id INTEGER NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    clause_type VARCHAR(128) NOT NULL,
    matched_text TEXT NOT NULL,
    confidence DOUBLE PRECISION,
    page_number INTEGER,
    extras JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE risk_assessments (
    id SERIAL PRIMARY KEY,
    document_version_id INTEGER NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    risk_level VARCHAR(32) NOT NULL,
    score DOUBLE PRECISION,
    rationale TEXT,
    details JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE crawl_jobs (
    id SERIAL PRIMARY KEY,
    institution_id INTEGER REFERENCES institutions(id) ON DELETE SET NULL,
    start_url TEXT,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    pages_crawled INTEGER NOT NULL DEFAULT 0,
    documents_found INTEGER NOT NULL DEFAULT 0,
    request JSONB,
    error_message TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE crawl_logs (
    id SERIAL PRIMARY KEY,
    crawl_job_id INTEGER REFERENCES crawl_jobs(id) ON DELETE CASCADE,
    event_type VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'INFO',
    component VARCHAR(64) NOT NULL DEFAULT 'crawler',
    message TEXT,
    details JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX ix_institutions_category ON institutions(category);
CREATE INDEX ix_institutions_name ON institutions(name);
CREATE INDEX ix_institutions_domain ON institutions(domain);
CREATE INDEX ix_institutions_active_priority ON institutions(active, crawl_priority);
CREATE INDEX ix_documents_institution_id ON documents(institution_id);
CREATE INDEX ix_documents_document_type ON documents(document_type);
CREATE INDEX ix_documents_institution_type ON documents(institution_id, document_type);
CREATE INDEX ix_documents_product_type ON documents(product_type);
CREATE INDEX ix_documents_status ON documents(status);
CREATE INDEX ix_document_versions_document_id ON document_versions(document_id);
CREATE INDEX ix_document_versions_sha256 ON document_versions(sha256);
CREATE INDEX ix_document_versions_fingerprint ON document_versions(fingerprint);
CREATE INDEX ix_document_versions_duplicate_of ON document_versions(duplicate_of_version_id);
CREATE INDEX ix_document_versions_is_current ON document_versions(is_current);
CREATE INDEX ix_extracted_text_document_version_id ON extracted_text(document_version_id);
CREATE INDEX ix_extracted_text_fingerprint ON extracted_text(text_fingerprint);
CREATE INDEX ix_clauses_document_version_id ON clauses(document_version_id);
CREATE INDEX ix_clauses_clause_type ON clauses(clause_type);
CREATE INDEX ix_clauses_type_confidence ON clauses(clause_type, confidence);
CREATE INDEX ix_clauses_document_version_type ON clauses(document_version_id, clause_type);
CREATE INDEX ix_risk_assessments_document_version_id ON risk_assessments(document_version_id);
CREATE INDEX ix_risk_assessments_risk_level ON risk_assessments(risk_level);
CREATE INDEX ix_risk_assessments_level_score ON risk_assessments(risk_level, score);
CREATE INDEX ix_crawl_jobs_institution_id ON crawl_jobs(institution_id);
CREATE INDEX ix_crawl_jobs_status ON crawl_jobs(status);
CREATE INDEX ix_crawl_jobs_status_started ON crawl_jobs(status, started_at);
CREATE INDEX ix_crawl_jobs_institution_status ON crawl_jobs(institution_id, status);
CREATE INDEX ix_crawl_logs_crawl_job_id ON crawl_logs(crawl_job_id);
CREATE INDEX ix_crawl_logs_event_type ON crawl_logs(event_type);
CREATE INDEX ix_crawl_logs_severity ON crawl_logs(severity);
CREATE INDEX ix_crawl_logs_component ON crawl_logs(component);
CREATE INDEX ix_crawl_logs_job_event ON crawl_logs(crawl_job_id, event_type);
CREATE INDEX ix_crawl_logs_created ON crawl_logs(created_at);
```

---

# File: database/session.py

## Purpose
SQLAlchemy engine/session setup and database dependency helpers.

## Code

```python
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from typing import Generator

from .models import Base


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5432/loan_crawler",
)


engine_kwargs = {"future": True, "pool_pre_ping": True}
if DATABASE_URL.startswith("sqlite"):
    engine_kwargs["connect_args"] = {"check_same_thread": False}

engine = create_engine(DATABASE_URL, **engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


def get_db() -> Generator:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
```

---

# File: alembic/env.py

## Purpose
Alembic migration environment wiring runtime database URL and SQLAlchemy metadata.

## Code

```python
import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
fileConfig(config.config_file_name)

# add your model's MetaData object here
import sys
sys.path.append(os.path.dirname(os.path.dirname(__file__)))
from database.models import Base

target_metadata = Base.metadata


def get_url():
    return os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/loan_crawler")


def run_migrations_offline():
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    configuration = config.get_section(config.config_ini_section)
    configuration["sqlalchemy.url"] = get_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
```

---

# File: alembic/script.py.mako

## Purpose
Alembic revision template.

## Code

```mako
%!
from alembic.migration import MigrationContext
from alembic.autogenerate import compare_metadata

def render_item(type_, name, autogen_context):
    return None
```

---

# File: alembic/versions/0001_initial.py

## Purpose
Initial Alembic migration for the main crawler intelligence schema.

## Code

```python
"""initial production schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-06-06 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "institutions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("category", sa.String(length=100), nullable=False),
        sa.Column("institution_type", sa.String(length=100), nullable=False),
        sa.Column("domain", sa.String(length=512), nullable=False),
        sa.Column("homepage_url", sa.Text(), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False, server_default="IN"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("crawl_priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("domain", name="uq_institutions_domain"),
    )
    op.create_index("ix_institutions_name", "institutions", ["name"])
    op.create_index("ix_institutions_domain", "institutions", ["domain"])
    op.create_index("ix_institutions_category", "institutions", ["category"])
    op.create_index("ix_institutions_active_priority", "institutions", ["active", "crawl_priority"])

    op.create_table(
        "documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("institution_id", sa.Integer(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("normalized_url", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("source_page_url", sa.Text(), nullable=True),
        sa.Column("document_type", sa.String(length=100), nullable=True),
        sa.Column("document_type_confidence", sa.Float(), nullable=True),
        sa.Column("product_type", sa.String(length=100), nullable=True),
        sa.Column("product_confidence", sa.Float(), nullable=True),
        sa.Column("discovery_score", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="discovered"),
        sa.Column("downloaded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("current_version_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("url", name="uq_documents_url"),
        sa.UniqueConstraint("normalized_url", name="uq_documents_normalized_url"),
    )
    op.create_index("ix_documents_institution_id", "documents", ["institution_id"])
    op.create_index("ix_documents_document_type", "documents", ["document_type"])
    op.create_index("ix_documents_institution_type", "documents", ["institution_id", "document_type"])
    op.create_index("ix_documents_product_type", "documents", ["product_type"])
    op.create_index("ix_documents_status", "documents", ["status"])

    op.create_table(
        "document_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=128), nullable=False),
        sa.Column("fingerprint", sa.String(length=128), nullable=True),
        sa.Column("duplicate_of_version_id", sa.Integer(), nullable=True),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_file_name", sa.String(length=255), nullable=True),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("mime_type", sa.String(length=255), nullable=True),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("extracted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ocr_performed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["duplicate_of_version_id"], ["document_versions.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("document_id", "sha256", name="uq_document_versions_document_sha256"),
    )
    op.create_foreign_key(
        "fk_documents_current_version_id",
        "documents",
        "document_versions",
        ["current_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_document_versions_document_id", "document_versions", ["document_id"])
    op.create_index("ix_document_versions_sha256", "document_versions", ["sha256"])
    op.create_index("ix_document_versions_fingerprint", "document_versions", ["fingerprint"])
    op.create_index("ix_document_versions_duplicate_of", "document_versions", ["duplicate_of_version_id"])
    op.create_index("ix_document_versions_is_current", "document_versions", ["is_current"])

    op.create_table(
        "extracted_text",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=True),
        sa.Column("ocr_text", sa.Text(), nullable=True),
        sa.Column("text_fingerprint", sa.String(length=128), nullable=True),
        sa.Column("extraction_method", sa.String(length=64), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("document_version_id", name="uq_extracted_text_document_version"),
    )
    op.create_index("ix_extracted_text_document_version_id", "extracted_text", ["document_version_id"])
    op.create_index("ix_extracted_text_fingerprint", "extracted_text", ["text_fingerprint"])

    op.create_table(
        "clauses",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("clause_type", sa.String(length=128), nullable=False),
        sa.Column("matched_text", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("extras", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_clauses_document_version_id", "clauses", ["document_version_id"])
    op.create_index("ix_clauses_clause_type", "clauses", ["clause_type"])
    op.create_index("ix_clauses_type_confidence", "clauses", ["clause_type", "confidence"])
    op.create_index("ix_clauses_document_version_type", "clauses", ["document_version_id", "clause_type"])

    op.create_table(
        "risk_assessments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("risk_level", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_risk_assessments_document_version_id", "risk_assessments", ["document_version_id"])
    op.create_index("ix_risk_assessments_risk_level", "risk_assessments", ["risk_level"])
    op.create_index("ix_risk_assessments_level_score", "risk_assessments", ["risk_level", "score"])

    op.create_table(
        "crawl_jobs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("institution_id", sa.Integer(), nullable=True),
        sa.Column("start_url", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("pages_crawled", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("documents_found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("request", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="SET NULL"),
    )
    op.create_index("ix_crawl_jobs_institution_id", "crawl_jobs", ["institution_id"])
    op.create_index("ix_crawl_jobs_status", "crawl_jobs", ["status"])
    op.create_index("ix_crawl_jobs_status_started", "crawl_jobs", ["status", "started_at"])
    op.create_index("ix_crawl_jobs_institution_status", "crawl_jobs", ["institution_id", "status"])

    op.create_table(
        "crawl_logs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("crawl_job_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="INFO"),
        sa.Column("component", sa.String(length=64), nullable=False, server_default="crawler"),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["crawl_job_id"], ["crawl_jobs.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_crawl_logs_crawl_job_id", "crawl_logs", ["crawl_job_id"])
    op.create_index("ix_crawl_logs_event_type", "crawl_logs", ["event_type"])
    op.create_index("ix_crawl_logs_severity", "crawl_logs", ["severity"])
    op.create_index("ix_crawl_logs_component", "crawl_logs", ["component"])
    op.create_index("ix_crawl_logs_job_event", "crawl_logs", ["crawl_job_id", "event_type"])
    op.create_index("ix_crawl_logs_created", "crawl_logs", ["created_at"])


def downgrade():
    op.drop_index("ix_crawl_logs_created", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_job_event", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_component", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_severity", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_event_type", table_name="crawl_logs")
    op.drop_index("ix_crawl_logs_crawl_job_id", table_name="crawl_logs")
    op.drop_table("crawl_logs")

    op.drop_index("ix_crawl_jobs_institution_status", table_name="crawl_jobs")
    op.drop_index("ix_crawl_jobs_status_started", table_name="crawl_jobs")
    op.drop_index("ix_crawl_jobs_status", table_name="crawl_jobs")
    op.drop_index("ix_crawl_jobs_institution_id", table_name="crawl_jobs")
    op.drop_table("crawl_jobs")

    op.drop_index("ix_risk_assessments_level_score", table_name="risk_assessments")
    op.drop_index("ix_risk_assessments_risk_level", table_name="risk_assessments")
    op.drop_index("ix_risk_assessments_document_version_id", table_name="risk_assessments")
    op.drop_table("risk_assessments")

    op.drop_index("ix_clauses_document_version_type", table_name="clauses")
    op.drop_index("ix_clauses_type_confidence", table_name="clauses")
    op.drop_index("ix_clauses_clause_type", table_name="clauses")
    op.drop_index("ix_clauses_document_version_id", table_name="clauses")
    op.drop_table("clauses")

    op.drop_index("ix_extracted_text_fingerprint", table_name="extracted_text")
    op.drop_index("ix_extracted_text_document_version_id", table_name="extracted_text")
    op.drop_table("extracted_text")

    op.drop_constraint("fk_documents_current_version_id", "documents", type_="foreignkey")
    op.drop_index("ix_document_versions_is_current", table_name="document_versions")
    op.drop_index("ix_document_versions_duplicate_of", table_name="document_versions")
    op.drop_index("ix_document_versions_fingerprint", table_name="document_versions")
    op.drop_index("ix_document_versions_sha256", table_name="document_versions")
    op.drop_index("ix_document_versions_document_id", table_name="document_versions")
    op.drop_table("document_versions")

    op.drop_index("ix_documents_status", table_name="documents")
    op.drop_index("ix_documents_product_type", table_name="documents")
    op.drop_index("ix_documents_institution_type", table_name="documents")
    op.drop_index("ix_documents_document_type", table_name="documents")
    op.drop_index("ix_documents_institution_id", table_name="documents")
    op.drop_table("documents")

    op.drop_index("ix_institutions_active_priority", table_name="institutions")
    op.drop_index("ix_institutions_category", table_name="institutions")
    op.drop_index("ix_institutions_domain", table_name="institutions")
    op.drop_index("ix_institutions_name", table_name="institutions")
    op.drop_table("institutions")
```

---

# File: alembic/versions/0002_add_financial_fields.py

## Purpose
Alembic migration adding financial_fields.

## Code

```python
"""add financial_fields table

Revision ID: 0002_add_financial_fields
Revises: 0001_initial
Create Date: 2026-06-13 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "0002_add_financial_fields"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "financial_fields",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_version_id", sa.Integer(), nullable=False),
        sa.Column("field_name", sa.String(length=128), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("matched_text", sa.Text(), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("extras", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["document_version_id"], ["document_versions.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_financial_fields_document_version", "financial_fields", ["document_version_id"])
    op.create_index("ix_financial_fields_name", "financial_fields", ["field_name"])


def downgrade():
    op.drop_index("ix_financial_fields_name", table_name="financial_fields")
    op.drop_index("ix_financial_fields_document_version", table_name="financial_fields")
    op.drop_table("financial_fields")
```

---

# File: api/main.py

## Purpose
FastAPI application exposing crawl, document, clause, risk, financial, search, health, and metrics endpoints.

## Code

```python
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import List

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy.orm import Session

from api import crud, schemas
from database.session import SessionLocal, get_db, init_db
from monitoring import metrics_response
from fastapi.responses import Response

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
        db.execute("SELECT 1")
        db.close()
        return {"status": "ok", "service": "loan-document-intelligence"}
    except Exception as exc:
        return {"status": "error", "service": "loan-document-intelligence", "error": str(exc)}


def _crawler_command(request: schemas.CrawlRequest) -> list[str]:
    command = [sys.executable, "main.py", "--max-pages", str(request.max_pages)]
    if request.start_url:
        command.extend(["--start-url", request.start_url])
    elif request.category:
        command.extend(["--category", request.category])
    return command


@app.post("/crawl", response_model=schemas.CrawlJobOut)
def trigger_crawl(request: schemas.CrawlRequest, db: Session = Depends(get_db)):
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
        "risk_level": details.get("risk_level") or details.get("level") or risk.risk_level,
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
    return crud.list_risks(db, limit=limit, risk_level=risk_level)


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
```

---

# File: api/crud.py

## Purpose
Database query and mutation helpers used by the FastAPI layer.

## Code

```python
from __future__ import annotations

from typing import List, Optional

from sqlalchemy import or_, func
from sqlalchemy.orm import Session, joinedload

from crawler.config import load_registry
from crawler.utils import normalize_url
from database import models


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
        query = query.filter(models.RiskAssessment.risk_level == risk_level)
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
```

---

# File: api/schemas.py

## Purpose
Pydantic request/response schemas for API endpoints.

## Code

```python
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
```

---

# File: vector/encoder.py

## Purpose
SentenceTransformer embedding loader and text encoder.

## Code

```python
from __future__ import annotations

import os
from functools import lru_cache
from typing import List

MODEL_NAME = os.getenv("SENTENCE_TRANSFORMER_MODEL", "all-MiniLM-L6-v2")


@lru_cache(maxsize=1)
def _model():
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:  # pragma: no cover - optional dependency.
        raise RuntimeError("SentenceTransformer model not available. Install sentence-transformers.") from exc
    return SentenceTransformer(MODEL_NAME)


def embed_texts(texts: List[str]):
    return _model().encode(texts, show_progress_bar=False)
```

---

# File: vector/indexer.py

## Purpose
Document text chunking and vector indexing into Qdrant.

## Code

```python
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
```

---

# File: vector/qdrant_client.py

## Purpose
Qdrant collection, upsert, and semantic search helpers.

## Code

```python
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
```

---

# File: tests/test_api_monitoring.py

## Purpose
Tests for API endpoints, monitoring, metrics, and database-backed responses.

## Code

```python
import os
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def setup_in_memory_db(db_url: str = "sqlite:///:memory:"):
    from database import session as db_session

    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    db_session.engine = engine
    db_session.SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    # defer creating tables until models are imported (caller should call init_db())
    return db_session


def test_api_endpoints_basic(monkeypatch, tmp_path):
    db_file = tmp_path / "test_api_monitoring.db"
    db_url = f"sqlite:///{db_file}" 
    db_session = setup_in_memory_db(db_url)

    # import FastAPI app after DB is configured
    from fastapi.testclient import TestClient
    import api.main as api_main
    from database import models

    # now that models are imported, create tables
    db_session.init_db()

    client = TestClient(api_main.app)

    # seed a simple institution and a document/version with financial and risk
    db = db_session.SessionLocal()
    inst = models.Institution(
        name="Test Bank",
        category="bank",
        institution_type="bank",
        domain="testbank.example",
        homepage_url="https://testbank.example",
    )
    db.add(inst)
    db.commit()
    db.refresh(inst)

    doc = models.Document(
        institution_id=inst.id,
        url="https://testbank.example/doc1",
        normalized_url="https://testbank.example/doc1",
        status="downloaded",
        downloaded=True,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    version = models.DocumentVersion(
        document_id=doc.id,
        sha256="sha-test",
        file_path="/tmp/doc.pdf",
        file_size=123,
        page_count=1,
        mime_type="application/pdf",
        is_current=True,
        extracted=True,
        ocr_performed=False,
    )
    db.add(version)
    db.commit()
    db.refresh(version)

    fin = models.FinancialField(
        document_version_id=version.id,
        field_name="processing_fee",
        value=2500.0,
        unit="INR",
        confidence=0.9,
        matched_text="Processing fee: 2500",
        page_number=1,
    )
    db.add(fin)

    risk = models.RiskAssessment(
        document_version_id=version.id,
        risk_level="CAUTION",
        score=0.6,
        rationale="test",
        details={"borrower_alerts": ["alert"], "warnings": ["warn"], "risk_level": "CAUTION", "overall_risk_score": 0.6},
    )
    db.add(risk)
    db.commit()

    # financial_fields endpoint
    resp = client.get("/financial_fields", params={"document_id": doc.id})
    assert resp.status_code == 200
    j = resp.json()
    assert any(f["field_name"] == "processing_fee" for f in j)

    # document alerts endpoint
    resp = client.get(f"/documents/{doc.id}/alerts")
    assert resp.status_code == 200
    assert resp.json().get("borrower_alerts") == ["alert"]

    # coverage endpoint
    resp = client.get("/coverage/institutions")
    assert resp.status_code == 200
    cov = resp.json()
    assert any(c.get("institution_id") == inst.id for c in cov)

    # crawl stats and metrics
    resp = client.get("/dashboard/crawl_stats")
    assert resp.status_code == 200

    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "# HELP" in resp.text or resp.headers.get("content-type")
```

---

# File: tests/test_classifier.py

## Purpose
Tests for product/document classifier behavior.

## Code

```python
from crawler.classifier import classify_document, classify_primary_product


def test_product_classifier_scores_home_loan():
    text = "This home loan agreement includes housing loan interest and foreclosure charges."
    results = classify_document(text)
    assert results[0]["product"] == "Home Loan"
    assert results[0]["confidence"] > 0


def test_green_loan_supported():
    primary = classify_primary_product("Green loan for solar loan and energy efficient assets.")
    assert primary["product"] == "Green Loan"
```

---

# File: tests/test_clause_engine.py

## Purpose
Tests for clause extraction from text/pages, deduplication, and risk mapping.

## Code

```python
from crawler.clauses.engine import extract_clauses, ClauseExtractor


def test_extract_from_text_detects_foreclosure():
    text = "This agreement contains a clause allowing foreclosure upon default of the borrower."
    clauses = extract_clauses(text=text)
    assert any(c.get("clause_type") == "FORECLOSURE" for c in clauses)


def test_extract_from_pages_assigns_source_page_and_prepayment():
    pages = [
        {"page_number": 1, "text": "Welcome to the loan agreement."},
        {"page_number": 2, "text": "The borrower may make a prepayment or part-payment at any time."},
    ]
    extractor = ClauseExtractor()
    clauses = extractor.extract_from_pages(pages)
    prepayments = [c for c in clauses if c.get("clause_type") == "PREPAYMENT"]
    assert len(prepayments) >= 1
    assert any(p.get("source_page") == 2 for p in prepayments)


def test_risk_level_mapping_for_foreclosure():
    text = "In case of default the lender can start foreclosure proceedings." 
    clauses = extract_clauses(text=text)
    f = next((c for c in clauses if c.get("clause_type") == "FORECLOSURE"), None)
    assert f is not None
    assert "risk_level" in f
    # known mapping in risk engine has FORECLOSURE -> 'CAUTION'
    assert f.get("risk_level") == "CAUTION"


def test_cross_page_clause_detection():
    # Clause split across pages (hyphenated across page break)
    pages = [
        {"page_number": 1, "text": "This page ends with pre-"},
        {"page_number": 2, "text": "payment is allowed under clause 4."},
    ]
    clauses = extract_clauses(pages=pages)
    assert any(c.get("clause_type") == "PREPAYMENT" for c in clauses)


def test_hyphenated_clause_in_text():
    text = "The lender may initiate fore-\nclosure in case of default."
    clauses = extract_clauses(text=text)
    assert any(c.get("clause_type") == "FORECLOSURE" for c in clauses)


def test_header_footer_noise_is_ignored():
    # repeated header containing the word 'recovery' should not trigger detection
    header = "Company Confidential - recovery department"
    pages = [
        {"page_number": 1, "text": header + "\nBody text no mention here."},
        {"page_number": 2, "text": header + "\nAnother body with no mention."},
        {"page_number": 3, "text": header + "\nStill nothing relevant."},
    ]
    clauses = extract_clauses(pages=pages)
    assert not any(c.get("clause_type") == "RECOVERY" for c in clauses)

    # if one page has a real recovery clause in body, it should be detected
    pages[1]["text"] = header + "\nThe recovery process will be initiated as follows."
    clauses2 = extract_clauses(pages=pages)
    assert any(c.get("clause_type") == "RECOVERY" for c in clauses2)


def test_duplicate_detections_are_deduped():
    pages = [
        {"page_number": 1, "text": "The lender may initiate foreclosure proceedings."},
        {"page_number": 2, "text": "Upon default the lender may initiate foreclosure proceedings."},
    ]
    clauses = extract_clauses(pages=pages)
    fore = [c for c in clauses if c.get("clause_type") == "FORECLOSURE"]
    # deduped, should be a single detection for the same matched text
    assert len(fore) == 1


def test_extract_from_pages_full_text_detection():
    """Clauses split across page boundaries are detected via full-text analysis."""
    extractor = ClauseExtractor()
    pages = [
        {"page_number": 1, "text": "The interest"},
        {"page_number": 2, "text": "rate shall be determined annually based on repo rate."},
    ]
    results = extractor.extract_from_pages(pages)
    types = [r["clause_type"] for r in results]
    assert "INTEREST_RATE" in types


def test_extract_from_pages_empty():
    """Empty page lists return empty results without error."""
    extractor = ClauseExtractor()
    assert extractor.extract_from_pages([]) == []


def test_extract_from_pages_all_empty_text():
    """Whitespace-only pages return empty results."""
    extractor = ClauseExtractor()
    pages = [{"page_number": 1, "text": "   "}, {"page_number": 2, "text": ""}]
    assert extractor.extract_from_pages(pages) == []


def test_extract_deduplication_prefers_page_anchored():
    """If a clause is found on a page, a full-text duplicate is not added."""
    extractor = ClauseExtractor()
    pages = [
        {"page_number": 1, "text": "The foreclosure process is described here."},
    ]
    results = extractor.extract_from_pages(pages)
    foreclosure_count = sum(1 for r in results if r["clause_type"] == "FORECLOSURE")
    assert foreclosure_count == 1
```

---

# File: tests/test_clauses.py

## Purpose
Tests for low-level clause detection and risk integration.

## Code

```python
from crawler.clauses.detectors import detect_clauses
from crawler.risk.engine import assess_risk


def test_detect_interest():
    text = "The interest rate for this loan is 12% per annum."
    res = detect_clauses(text)
    assert any(r["type"] == "INTEREST_RATE" for r in res)


def test_asset_seizure_is_dangerous():
    text = "On default, the lender may repossess and auction the secured asset."
    clauses = detect_clauses(text)
    risk = assess_risk(clauses)
    assert any(r["type"] == "ASSET_SEIZURE" for r in clauses)
    assert any(r["type"] == "AUCTION" for r in clauses)
    assert risk["level"] == "DANGEROUS"
```

---

# File: tests/test_financial_engine.py

## Purpose
Tests for financial field extraction and normalization.

## Code

```python
import pytest
from crawler.financial.engine import FinancialExtractor


def make_page(n, text):
    return {'page_number': n, 'text': text}


def test_detect_interest_and_apr_per_page():
    pages = [
        make_page(1, "Interest Rate: 12.5%\nProcessing Fee: Rs. 1,000"),
        make_page(2, "APR: 13.2%\nLate fee: Rs. 500"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    fields = {r['field_name']: r for r in res}
    assert 'interest_rate' in fields
    assert fields['interest_rate']['value'] == 12.5
    assert fields['interest_rate']['unit'] == '%'
    assert fields['interest_rate']['source_page'] == 1

    assert 'apr' in fields
    assert fields['apr']['value'] == 13.2
    assert fields['apr']['source_page'] == 2


def test_detect_money_and_units():
    pages = [make_page(1, "Processing Fee: ₹2,500\nBounce charge: 3000" )]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    # processing_fee should parse as number
    pf = [r for r in res if r['field_name']=='processing_fee']
    assert len(pf) == 1
    assert pf[0]['value'] == 2500.0


def test_cross_page_hyphenation_detection():
    # simulate 'pre-\npayment' split across pages
    pages = [
        make_page(1, "Some clause about pre-"),
        make_page(2, "payment charge: Rs. 1000")
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    pp = [r for r in res if r['field_name']=='prepayment_charge']
    assert len(pp) == 1
    assert pp[0]['value'] == 1000.0


def test_multi_currency_extraction():
    pages = [
        make_page(1, "Processing Fee: $1,200"),
        make_page(2, "Processing Fee: Rs 1,000"),
        make_page(3, "Processing Fee: €500"),
        make_page(4, "Processing Fee: £750"),
        make_page(5, "Processing Fee: INR 2,000"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    fees = [r for r in res if r['field_name']=='processing_fee']
    # Expect one detection per distinct numeric value
    vals_units = {(f['value'], f['unit']) for f in fees}
    assert (1200.0, 'USD') in vals_units
    assert (1000.0, 'INR') in vals_units
    assert (500.0, 'EUR') in vals_units
    assert (750.0, 'GBP') in vals_units
    assert (2000.0, 'INR') in vals_units


def test_percentage_variants():
    pages = [
        make_page(1, "Interest Rate: 12%"),
        make_page(2, "Interest Rate: 12 percent"),
        make_page(3, "Interest Rate: 12 per cent"),
        make_page(4, "Interest Rate: 12% p.a."),
        make_page(5, "Interest Rate: 12 per annum"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    ir = [r for r in res if r['field_name']=='interest_rate']
    # All variants represent same numeric value; engine dedupes by value, so ensure we have the normalized value
    assert any(r['value']==12.0 and r['unit']=='%' for r in ir)


def test_numeric_normalization_and_dedupe():
    pages = [
        make_page(1, "Processing Fee: Rs. 1,000"),
        make_page(2, "Processing Fee: Rs 1000"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    pf = [r for r in res if r['field_name']=='processing_fee']
    # Both formats should normalize to a single detection
    assert len(pf) == 1
    assert pf[0]['value'] == 1000.0


def test_page_mapping_split_phrase():
    # 'processing' on page1 and 'fee: Rs 1000' on page2 should match full-text and map to page2
    pages = [
        make_page(1, "processing"),
        make_page(2, "fee: Rs 1000"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    pf = [r for r in res if r['field_name']=='processing_fee']
    assert len(pf) == 1
    assert pf[0]['value'] == 1000.0
    assert pf[0]['source_page'] == 2
```

---

# File: tests/test_ocr.py

## Purpose
Tests for OCR engine selection and fallback behavior.

## Code

```python
import types
from pathlib import Path

import numpy as np

import crawler.ocr as ocr_mod


class FakeImage:
    def convert(self, mode):
        return self

    def __array__(self, dtype=None):
        return np.zeros((2, 2, 3), dtype=np.uint8)


class FakePixmap:
    def tobytes(self, fmt):
        return b"dummy"


class FakePage:
    def get_pixmap(self, dpi=200):
        return FakePixmap()


def fake_fitz_open(path):
    # two pages
    return [FakePage(), FakePage()]


def test_paddle_singleton(monkeypatch):
    # Reset cached instance and enable paddle
    monkeypatch.setattr(ocr_mod, "_paddle_ocr_instance", None, raising=False)
    monkeypatch.setattr(ocr_mod, "_PADDLE_AVAILABLE", True, raising=False)

    class FakePaddleOCR:
        instances = 0

        def __init__(self, *args, **kwargs):
            FakePaddleOCR.instances += 1

        def ocr(self, arr, cls=False):
            return [[[None, ["hello"]]]]

    monkeypatch.setattr(ocr_mod, "PaddleOCR", FakePaddleOCR, raising=False)
    monkeypatch.setattr(ocr_mod, "fitz", types.SimpleNamespace(open=fake_fitz_open))
    monkeypatch.setattr("PIL.Image.open", lambda fp: FakeImage())

    res1 = ocr_mod.ocr_pdf(Path("dummy.pdf"))
    assert "hello" in res1
    assert FakePaddleOCR.instances == 1

    # second call should reuse same PaddleOCR instance
    res2 = ocr_mod.ocr_pdf(Path("dummy2.pdf"))
    assert FakePaddleOCR.instances == 1


def test_tesseract_fallback(monkeypatch):
    monkeypatch.setattr(ocr_mod, "_paddle_ocr_instance", None, raising=False)
    monkeypatch.setattr(ocr_mod, "_PADDLE_AVAILABLE", False, raising=False)
    monkeypatch.setattr(ocr_mod, "_TESSERACT_AVAILABLE", True, raising=False)

    monkeypatch.setattr(ocr_mod, "fitz", types.SimpleNamespace(open=fake_fitz_open))
    monkeypatch.setattr("PIL.Image.open", lambda fp: FakeImage())

    monkeypatch.setattr(
        ocr_mod, "pytesseract", types.SimpleNamespace(image_to_string=lambda img: "tess_text"), raising=False
    )

    out = ocr_mod.ocr_pdf(Path("dummy.pdf"))
    # two pages -> two occurrences
    assert out.count("tess_text") == 2
```

---

# File: tests/test_risk_engine.py

## Purpose
Tests for risk assessment scoring and warnings.

## Code

```python
from crawler.risk.engine import assess_risk


def make_clause(t, confidence=1.0, page=None, text=None):
    return {"type": t, "confidence": confidence, "source_page": page, "matched_text": text}


def make_financial(name, value=None, unit=None, confidence=1.0, matched_text=None):
    return {"field_name": name, "value": value, "unit": unit, "confidence": confidence, "matched_text": matched_text}


def test_clause_dangerous_asset_seizure():
    clauses = [make_clause("ASSET_SEIZURE", confidence=1.0)]
    r = assess_risk(clauses)
    assert r["risk_level"] == "DANGEROUS"
    assert r["overall_risk_score"] >= 0.9
    assert any("ASSET_SEIZURE" in f.get("name", "") for f in r["risk_factors"])


def test_financial_penal_interest_high():
    financials = [make_financial("penal_interest", 12.0, "%", confidence=0.9)]
    r = assess_risk([], financials)
    assert r["risk_level"] in {"RISKY", "DANGEROUS"}
    assert any(f["name"] == "penal_interest" for f in r["risk_factors"])


def test_financial_processing_fee_high():
    financials = [make_financial("processing_fee", 15000.0, "INR", confidence=1.0)]
    r = assess_risk([], financials)
    assert r["risk_level"] in {"RISKY", "CAUTION"}
    assert any(f["name"] == "processing_fee" for f in r["risk_factors"])


def test_combined_clause_and_financial():
    clauses = [make_clause("ARBITRATION", confidence=0.9)]
    financials = [make_financial("penal_interest", 8.0, "%", confidence=1.0)]
    r = assess_risk(clauses, financials)
    # penal interest should push level to at least RISKY or CAUTION
    assert r["risk_level"] in {"CAUTION", "RISKY", "DANGEROUS"}
    assert len(r["risk_factors"]) >= 2
```

---

# File: tests/test_utils.py

## Purpose
Tests for shared URL utility helpers.

## Code

```python
from crawler.utils import is_calendar_trap, normalize_url


def test_normalize_url_removes_tracking_and_fragment():
    url = "HTTPS://Example.COM/a/../loan.pdf?utm_source=x&b=2&a=1#section"
    assert normalize_url(url) == "https://example.com/loan.pdf?a=1&b=2"


def test_calendar_trap_detection():
    assert is_calendar_trap("https://example.com/news/2026/06/07/")
```

---
