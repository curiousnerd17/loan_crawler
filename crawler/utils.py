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
