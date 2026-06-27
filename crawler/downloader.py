from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import random
import re
import socket
import threading
import time
import urllib.robotparser
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
import requests.exceptions
from requests.adapters import HTTPAdapter

from crawler.utils import normalize_url

# ─────────────────────────────── directories ──────────────────────────────────

RAW_DIR = Path("storage/raw")
RAW_DIR.mkdir(parents=True, exist_ok=True)

# ─────────────────────────────── constants ────────────────────────────────────

# (connect_timeout_s, read_timeout_s).  Large PDFs on slow RBI/bank servers
# can take 30–60 s to complete; 10 s is plenty for TCP handshake.
DEFAULT_TIMEOUT: tuple[int, int] = (10, 60)

MAX_REDIRECTS = 10

# Hard cap: refuse to stream more than 100 MB into storage/raw.
MAX_RESPONSE_BYTES = 100 * 1_024 * 1_024  # 100 MB
_CHUNK_SIZE = 512 * 1_024                 # 512 KB streaming chunks

ALLOWED_SCHEMES = frozenset({"http", "https"})

# Content-Types we are willing to persist.  None / missing header → allowed
# (the pipeline will fingerprint and decide).
ALLOWED_MIME_PREFIXES: tuple[str, ...] = (
    "application/pdf",
    "application/octet-stream",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "text/html",
    "text/plain",
)

# HTTP codes where retrying is pointless (client-side or permanent errors).
FATAL_STATUS_CODES: frozenset[int] = frozenset(
    {400, 401, 403, 404, 405, 406, 410, 451}
)
# HTTP codes that are transient and worth retrying.
TRANSIENT_STATUS_CODES: frozenset[int] = frozenset(
    {408, 429, 500, 502, 503, 504}
)

# Private / reserved IP ranges — SSRF targets.
_PRIVATE_NETWORKS: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),   # carrier-grade NAT
    ipaddress.ip_network("127.0.0.0/8"),     # loopback
    ipaddress.ip_network("169.254.0.0/16"),  # link-local / cloud metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),   # benchmark testing
    ipaddress.ip_network("198.51.100.0/24"), # TEST-NET-2
    ipaddress.ip_network("203.0.113.0/24"),  # TEST-NET-3
    ipaddress.ip_network("240.0.0.0/4"),     # reserved
    ipaddress.ip_network("::1/128"),         # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),        # IPv6 unique local
    ipaddress.ip_network("fe80::/10"),       # IPv6 link-local
]

# Pool of User-Agent strings rotated per attempt.
USER_AGENTS: list[str] = [
    "loan-crawler/2.0 (+https://example.com; document-intelligence)",
    "Mozilla/5.0 (compatible; LoanDocCrawler/2.0; +https://example.com)",
    "LoanDocumentSpider/2.0 (India NBFC/Bank Disclosure Crawler; +https://example.com)",
]

DEFAULT_HEADERS: dict[str, str] = {
    "Accept": "application/pdf,application/octet-stream,text/html,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Connection": "keep-alive",
}

# Exponential back-off: delay = min(_BACKOFF_MAX, _BACKOFF_BASE * 2**attempt)
_BACKOFF_BASE = 1.0   # seconds
_BACKOFF_MAX = 30.0   # seconds ceiling

# Default per-domain politeness delay (seconds) for direct document downloads.
# 0.0 means "no throttle" so existing/test callers are unaffected; the pipeline
# passes a positive value so PDF fetches do not hammer a single bank/NBFC host.
DEFAULT_DOMAIN_DELAY = 0.0

# HTTP status codes that carry a Location header we may follow.
_REDIRECT_STATUS_CODES: frozenset[int] = frozenset({301, 302, 303, 307, 308})

# ─────────────────────────────── metrics ──────────────────────────────────────
# Registered in this module (not monitoring.py) to keep it self-contained.
# The same prometheus_client registry is shared process-wide, so these metrics
# appear alongside the pipeline metrics in /metrics.

try:
    from prometheus_client import Counter as _Counter
    from prometheus_client import Histogram as _Histogram

    _DL_TOTAL = _Counter(
        "loancrawler_download_requests_total",
        "Download attempts by final status",
        ["status"],
    )
    _DL_DURATION = _Histogram(
        "loancrawler_download_duration_seconds",
        "End-to-end download duration in seconds",
        buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0),
    )
    _DL_BYTES = _Counter(
        "loancrawler_download_bytes_total",
        "Total bytes written to storage/raw",
    )
    _DL_RETRIES = _Counter(
        "loancrawler_download_retries_total",
        "Per-attempt retry events by reason",
        ["reason"],
    )

    def _m_done(status: str) -> None:
        _DL_TOTAL.labels(status=status).inc()

    def _m_duration(sec: float) -> None:
        _DL_DURATION.observe(sec)

    def _m_bytes(n: int) -> None:
        _DL_BYTES.inc(n)

    def _m_retry(reason: str) -> None:
        _DL_RETRIES.labels(reason=reason).inc()

except Exception:  # prometheus_client absent or metric already registered
    def _m_done(status: str) -> None:
        pass

    def _m_duration(sec: float) -> None:
        pass

    def _m_bytes(n: int) -> None:
        pass

    def _m_retry(reason: str) -> None:
        pass

# ─────────────────────────── structured logger ────────────────────────────────
# Lazily initialised so importing this module has no file-system side-effects
# until the first download is attempted.

_log: logging.Logger | None = None


def _logger() -> logging.Logger:
    global _log
    if _log is None:
        try:
            from crawler.structured_logging import get_logger
            _log = get_logger("crawler.downloader")
        except Exception:
            _log = logging.getLogger("crawler.downloader")
    return _log


# ─────────────────────────── connection pool ──────────────────────────────────
# One shared Session with a bounded HTTPAdapter keeps TCP connections alive
# across downloads and limits total open sockets.

def _build_session() -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(
        pool_connections=10,
        pool_maxsize=20,
        max_retries=0,  # we manage retries ourselves for fine-grained classification
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.max_redirects = MAX_REDIRECTS
    return session


_session: requests.Session = _build_session()


# ─────────────────────────── per-domain rate limiter ──────────────────────────
# Direct document downloads bypass Scrapy's scheduler, so they also bypass
# DOWNLOAD_DELAY / AUTOTHROTTLE.  This thread-safe limiter re-introduces a minimum
# spacing between successive requests to the *same* host, regardless of how many
# worker threads are issuing downloads concurrently.


class _DomainRateLimiter:
    """Enforce a minimum interval between requests to the same domain.

    Thread-safe: the next-allowed timestamp is reserved under a lock so that
    concurrent callers for one domain queue up rather than all firing at once;
    the actual sleep happens outside the lock so other domains are unaffected.
    """

    def __init__(self) -> None:
        self._next_allowed: dict[str, float] = {}
        self._lock = threading.Lock()

    def acquire(self, domain: str, delay: float) -> None:
        if delay <= 0 or not domain:
            return
        with self._lock:
            now = time.monotonic()
            earliest = self._next_allowed.get(domain, 0.0)
            start_at = max(now, earliest)
            self._next_allowed[domain] = start_at + delay
        wait_for = start_at - time.monotonic()
        if wait_for > 0:
            time.sleep(wait_for)


_domain_rate_limiter = _DomainRateLimiter()


# ─────────────────────────────── data types ───────────────────────────────────


@dataclass(frozen=True)
class DownloadResult:
    url: str
    path: Path
    content_type: str | None
    file_size: int
    status_code: int
    # True when the server returned 304 Not Modified — content has not changed.
    # Callers should skip re-processing when this flag is set.
    unchanged: bool = False


# ─────────────────────────── ETag / conditional GET ───────────────────────────


class ETagCache:
    """Thread-safe cache of ETag and Last-Modified values for incremental crawling.

    Persists to a JSON file so that conditional GET headers survive process
    restarts.  Call :meth:`save` explicitly (e.g. at spider close) rather than
    on every update — writing on every update would be too expensive.

    Usage::

        cache = ETagCache()                           # loads storage/etag_cache.json
        result = download_file(url, etag_cache=cache) # sends If-None-Match header
        if result and result.unchanged:               # 304 Not Modified
            ...
        cache.save()                                  # persist updates
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or Path("storage/etag_cache.json")
        self._cache: dict[str, dict[str, str]] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                self._cache = json.loads(self._path.read_text(encoding="utf-8"))
            except Exception:
                self._cache = {}

    def save(self) -> None:
        """Flush the in-memory cache to disk."""
        with self._lock:
            snapshot = dict(self._cache)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(snapshot, indent=2, ensure_ascii=True),
                encoding="utf-8",
            )
        except Exception:
            pass

    def get(self, url: str) -> dict[str, str]:
        """Return a copy of the cached ETag/Last-Modified dict for *url*."""
        with self._lock:
            return dict(self._cache.get(url, {}))

    def update(self, url: str, etag: str | None, last_modified: str | None) -> None:
        """Store the ETag and/or Last-Modified values returned by the server."""
        entry: dict[str, str] = {}
        if etag:
            entry["etag"] = etag
        if last_modified:
            entry["last_modified"] = last_modified
        if entry:
            with self._lock:
                self._cache[url] = entry


# ─────────────────────────── URL validation ───────────────────────────────────


def _validate_url(url: str) -> None:
    """
    Raise ValueError if *url* is structurally invalid or uses a disallowed
    scheme.  Credentials embedded in the URL are also rejected.
    """
    if not url:
        raise ValueError("Empty URL")
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError(f"Disallowed scheme: {parsed.scheme!r}")
    if not parsed.netloc:
        raise ValueError(f"Missing host in URL: {url!r}")
    if parsed.username or parsed.password:
        raise ValueError("Credentials embedded in URL are not allowed")


# ─────────────────────────── SSRF protection ──────────────────────────────────


def _is_ssrf_target(hostname: str) -> bool:
    """
    Return True if *hostname* resolves to a private or reserved IP address.

    Uses socket.getaddrinfo for resolution, which handles both DNS names and
    literal IP addresses (including decimal/hex/octal notation).

    TOCTOU note: there is a gap between this validation and the TCP connection
    inside requests.  A DNS rebinding attack could exploit this window.
    Mitigated in practice by short DNS TTLs on legitimate external domains and
    by running the crawler inside a network-isolated container.
    """
    if not hostname:
        return False
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        # Resolution failure is not an SSRF risk; let requests surface the error.
        return False
    for _family, _type, _proto, _canon, sockaddr in infos:
        ip_str = sockaddr[0]
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if any(addr in net for net in _PRIVATE_NETWORKS):
            return True
    return False


class _SSRFRedirectError(Exception):
    """Raised when an HTTP redirect points at a private/reserved SSRF target."""

    def __init__(self, location: str) -> None:
        super().__init__(f"Redirect to SSRF target blocked: {location}")
        self.location = location


def _safe_get(
    session: requests.Session,
    url: str,
    *,
    timeout,
    headers: dict[str, str],
    max_redirects: int = MAX_REDIRECTS,
) -> requests.Response:
    """GET *url*, following redirects manually with per-hop SSRF re-validation.

    ``requests``' built-in redirect handling would follow a ``Location`` to a
    private/internal host without re-checking it — defeating the initial SSRF
    guard (a public URL can 302 to ``http://169.254.169.254/``).  We therefore
    disable automatic redirects and validate every hop ourselves before
    following it.

    Raises
    ------
    _SSRFRedirectError
        A redirect target resolves to a private/reserved address.
    ValueError
        A redirect target is structurally invalid or uses a bad scheme.
    requests.exceptions.TooManyRedirects
        More than *max_redirects* hops were encountered.
    """
    current = url
    for _hop in range(max_redirects + 1):
        response = session.get(
            current,
            timeout=timeout,
            headers=headers,
            allow_redirects=False,
            stream=True,
        )
        if response.status_code in _REDIRECT_STATUS_CODES and "location" in response.headers:
            location = urljoin(current, response.headers["location"])
            # Release the redirect response's connection before the next hop.
            response.close()
            _validate_url(location)
            if _is_ssrf_target(urlparse(location).hostname or ""):
                raise _SSRFRedirectError(location)
            current = normalize_url(location)
            continue
        return response
    raise requests.exceptions.TooManyRedirects(
        f"Exceeded {max_redirects} redirects starting at {url!r}"
    )


# ─────────────────────────── MIME validation ──────────────────────────────────


def _is_allowed_mime(content_type: str | None) -> bool:
    """
    Return True if the Content-Type indicates a file type we want to store.
    A missing header is allowed — the pipeline will fingerprint the content.
    """
    if content_type is None:
        return True
    ct = content_type.lower().split(";")[0].strip()
    return any(ct.startswith(prefix) for prefix in ALLOWED_MIME_PREFIXES)


# ─────────────────────────── retry classification ─────────────────────────────


def _classify_status(code: int) -> str:
    """Return ``'ok'``, ``'retry'``, or ``'fatal'`` for an HTTP status code."""
    if 200 <= code < 300:
        return "ok"
    if code in FATAL_STATUS_CODES:
        return "fatal"
    if code in TRANSIENT_STATUS_CODES:
        return "retry"
    # Unhandled 3xx (redirect limit exceeded before requests raises), unknown
    # 4xx/5xx — treat as fatal rather than retry-loop indefinitely.
    return "fatal"


def _classify_exception(exc: Exception) -> str:
    """Return ``'retry'`` or ``'fatal'`` for a ``requests`` exception."""
    if isinstance(
        exc,
        (
            requests.exceptions.SSLError,       # cert error will not heal on retry
            requests.exceptions.TooManyRedirects,
            requests.exceptions.URLRequired,
            requests.exceptions.MissingSchema,
            requests.exceptions.InvalidSchema,
            requests.exceptions.InvalidURL,
        ),
    ):
        return "fatal"
    # ConnectionError, Timeout, ChunkedEncodingError → transient, worth retrying
    return "retry"


# ─────────────────────────── filename helper ──────────────────────────────────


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


# ─────────────────────────── robots.txt cache ─────────────────────────────────


class _RobotsEntry:
    __slots__ = ("parser", "expires_at")

    def __init__(
        self,
        parser: urllib.robotparser.RobotFileParser,
        ttl: float = 3_600.0,
    ) -> None:
        self.parser = parser
        self.expires_at = time.monotonic() + ttl


class RobotsCache:
    """
    Thread-safe per-domain cache of parsed robots.txt files.

    Entries expire after *ttl* seconds (default: 1 hour).

    Fail-open policy: any fetch error (network failure, non-200 status) sets
    ``parser.allow_all = True`` so that ``can_fetch()`` returns ``True``.
    ``urllib.robotparser`` returns ``False`` when ``last_checked == 0`` (i.e.
    the parser was never successfully read), so we must set ``allow_all``
    explicitly rather than relying on the empty-parser default.

    Thread safety: a per-domain lock serialises fetches for the same domain
    while allowing different domains to be fetched concurrently.  A
    double-checked locking pattern avoids redundant network requests.
    """

    def __init__(self, ttl: float = 3_600.0, fetch_timeout: float = 5.0) -> None:
        self._cache: dict[str, _RobotsEntry] = {}
        self._lock = threading.Lock()             # protects _cache and _domain_locks
        self._domain_locks: dict[str, threading.Lock] = {}
        self._ttl = ttl
        self._fetch_timeout = fetch_timeout

    def _fetch(self, robots_url: str) -> urllib.robotparser.RobotFileParser:
        parser = urllib.robotparser.RobotFileParser()
        parser.set_url(robots_url)
        try:
            resp = requests.get(
                robots_url,
                timeout=self._fetch_timeout,
                headers={**DEFAULT_HEADERS, "User-Agent": USER_AGENTS[0]},
                allow_redirects=False,  # a redirecting robots.txt → treat as absent
            )
            if resp.status_code == 200:
                parser.parse(resp.text.splitlines())
            else:
                # Non-200 / redirect (404, 403, 301, …) → no rules → fail-open.
                parser.allow_all = True
        except Exception:
            # Network error → fail-open.
            parser.allow_all = True
        return parser

    def can_fetch(self, url: str, user_agent: str = "*") -> bool:
        """Return True if robots.txt permits fetching *url*."""
        parsed = urlparse(url)
        domain_key = f"{parsed.scheme}://{parsed.netloc}"
        now = time.monotonic()

        # Fast path: cache hit.
        with self._lock:
            entry = self._cache.get(domain_key)
            if entry is not None and entry.expires_at > now:
                return entry.parser.can_fetch(user_agent, url)
            # Get-or-create a per-domain lock so only one thread fetches
            # robots.txt for this domain at a time.
            if domain_key not in self._domain_locks:
                self._domain_locks[domain_key] = threading.Lock()
            domain_lock = self._domain_locks[domain_key]

        # Serialise fetches for this domain; different domains run in parallel.
        with domain_lock:
            # Double-check: another thread may have populated the cache while
            # we were waiting for domain_lock.
            with self._lock:
                entry = self._cache.get(domain_key)
                if entry is not None and entry.expires_at > now:
                    return entry.parser.can_fetch(user_agent, url)

            robots_url = f"{domain_key}/robots.txt"
            parser = self._fetch(robots_url)
            entry = _RobotsEntry(parser, self._ttl)
            with self._lock:
                self._cache[domain_key] = entry
            return parser.can_fetch(user_agent, url)


# Module-level robots cache shared across all download_file calls.
robots_cache = RobotsCache()


# ─────────────────────────────── public API ───────────────────────────────────


def download_file(
    url: str,
    timeout: int | tuple[int, int] = DEFAULT_TIMEOUT,
    retries: int = 3,
    user_agents: list[str] | None = None,
    cancel_event: threading.Event | None = None,
    check_robots: bool = False,
    etag_cache: ETagCache | None = None,
    domain_delay: float = DEFAULT_DOMAIN_DELAY,
) -> DownloadResult | None:
    """
    Download *url* and return a :class:`DownloadResult`, or ``None`` on failure.

    Parameters
    ----------
    url:
        Absolute HTTP/HTTPS URL to fetch.
    timeout:
        ``(connect_s, read_s)`` tuple, or a single int used as read timeout
        with a 10-second connect timeout.
    retries:
        Maximum number of attempts for transient failures (429, 5xx, network
        errors).  Fatal errors (404, SSL, invalid URL) do not retry.
    user_agents:
        Pool of User-Agent strings rotated randomly across attempts.
        Defaults to the module-level :data:`USER_AGENTS` list.
    cancel_event:
        :class:`threading.Event`.  When set, the download is aborted before
        the next attempt (or between streaming chunks).
    check_robots:
        When ``True``, consult the site's ``robots.txt`` before downloading.
        Defaults to ``False`` so existing pipeline calls are unaffected.
    etag_cache:
        :class:`ETagCache` instance.  When provided, ``If-None-Match`` and
        ``If-Modified-Since`` headers are added using cached values, enabling
        conditional GET.  A 304 Not Modified response returns a
        :class:`DownloadResult` with ``unchanged=True`` rather than ``None``
        so callers can distinguish "unchanged" from "failed".
    domain_delay:
        Minimum spacing (seconds) between successive downloads from the same
        host.  Defaults to ``0.0`` (no throttle) for backward compatibility;
        the pipeline passes a positive value so document fetches stay polite.
    """
    log = _logger()

    # ── normalise timeout ──────────────────────────────────────────────────────
    if isinstance(timeout, int):
        # Preserve backward-compat: callers that pass timeout=30 get (10, 30).
        timeout = (min(10, timeout), timeout)

    ua_pool = user_agents if user_agents is not None else USER_AGENTS

    # ── 1. URL validation ─────────────────────────────────────────────────────
    try:
        _validate_url(url)
    except ValueError as exc:
        log.warning(
            "URL validation failed — skipping download",
            extra={
                "component": "crawler.downloader",
                "details": {"url": url, "reason": str(exc)},
            },
        )
        _m_done("invalid_url")
        return None

    normalized = normalize_url(url)
    parsed = urlparse(normalized)

    # ── 2. SSRF protection ────────────────────────────────────────────────────
    if _is_ssrf_target(parsed.hostname or ""):
        log.warning(
            "SSRF target blocked — request suppressed",
            extra={
                "component": "crawler.downloader",
                "details": {"url": normalized},
            },
        )
        _m_done("ssrf_blocked")
        return None

    # ── 3. robots.txt compliance hook ─────────────────────────────────────────
    if check_robots:
        ua_for_robots = ua_pool[0] if ua_pool else "*"
        if not robots_cache.can_fetch(normalized, ua_for_robots):
            log.info(
                "robots.txt disallows URL — skipping",
                extra={
                    "component": "crawler.downloader",
                    "details": {"url": normalized},
                },
            )
            _m_done("robots_blocked")
            return None

    # ── 4. per-domain politeness throttle ─────────────────────────────────────
    # Document downloads bypass Scrapy's DOWNLOAD_DELAY/AUTOTHROTTLE, so re-apply
    # a minimum spacing per host here.  Done once per call (not per attempt) so
    # retries/back-off are unaffected.
    _domain_rate_limiter.acquire(parsed.hostname or "", domain_delay)

    # ── 5. retry loop ─────────────────────────────────────────────────────────
    last_error: Exception | None = None
    t0 = time.monotonic()

    for attempt in range(max(1, retries)):

        # Graceful cancellation — checked before each attempt.
        if cancel_event is not None and cancel_event.is_set():
            log.info(
                "Download cancelled before attempt",
                extra={
                    "component": "crawler.downloader",
                    "details": {"url": normalized, "attempt": attempt},
                },
            )
            _m_done("cancelled")
            return None

        ua = random.choice(ua_pool) if ua_pool else USER_AGENTS[0]
        headers = {**DEFAULT_HEADERS, "User-Agent": ua}

        # ── conditional GET headers (incremental crawling) ────────────────
        if etag_cache is not None:
            cached = etag_cache.get(normalized)
            if cached.get("etag"):
                headers["If-None-Match"] = cached["etag"]
            if cached.get("last_modified"):
                headers["If-Modified-Since"] = cached["last_modified"]

        try:
            try:
                response = _safe_get(
                    _session,
                    normalized,
                    timeout=timeout,
                    headers=headers,
                )
            except _SSRFRedirectError as exc:
                log.warning(
                    "Redirect to SSRF target blocked — request suppressed",
                    extra={
                        "component": "crawler.downloader",
                        "details": {"url": normalized, "location": exc.location},
                    },
                )
                _m_done("ssrf_blocked")
                return None
            except ValueError as exc:
                log.warning(
                    "Invalid redirect target — skipping download",
                    extra={
                        "component": "crawler.downloader",
                        "details": {"url": normalized, "reason": str(exc)},
                    },
                )
                _m_done("invalid_url")
                return None

            # ── 304 Not Modified ───────────────────────────────────────────
            # Must be handled before _classify_status(), which would otherwise
            # treat 304 as a fatal/unknown code.
            if response.status_code == 304:
                log.info(
                    "Server returned 304 Not Modified — content unchanged",
                    extra={
                        "component": "crawler.downloader",
                        "details": {"url": normalized},
                    },
                )
                _m_done("unchanged")
                return DownloadResult(
                    url=normalized,
                    path=Path(),
                    content_type=None,
                    file_size=0,
                    status_code=304,
                    unchanged=True,
                )

            verdict = _classify_status(response.status_code)

            # ── fatal HTTP status ─────────────────────────────────────────────
            if verdict == "fatal":
                log.warning(
                    "Non-retryable HTTP status",
                    extra={
                        "component": "crawler.downloader",
                        "details": {
                            "url": normalized,
                            "status_code": response.status_code,
                        },
                    },
                )
                _m_done("http_error")
                return None

            # ── transient HTTP status — back off and retry ────────────────────
            if verdict == "retry":
                # Honour Retry-After if the server sends one (common for 429).
                raw_retry_after = response.headers.get("Retry-After", "") or ""
                server_delay = int(raw_retry_after) if raw_retry_after.isdigit() else 0
                backoff = min(_BACKOFF_MAX, _BACKOFF_BASE * (2 ** attempt))
                delay = max(float(server_delay), backoff)

                log.info(
                    "Transient HTTP error — will retry",
                    extra={
                        "component": "crawler.downloader",
                        "details": {
                            "url": normalized,
                            "status_code": response.status_code,
                            "attempt": attempt + 1,
                            "delay_s": round(delay, 2),
                        },
                    },
                )
                _m_retry(f"http_{response.status_code}")
                last_error = requests.exceptions.HTTPError(
                    f"HTTP {response.status_code}", response=response
                )
                if attempt + 1 < max(1, retries):
                    time.sleep(delay)
                continue

            # ── 200-range: check MIME before streaming the body ───────────────
            content_type = response.headers.get("content-type")
            if not _is_allowed_mime(content_type):
                log.info(
                    "MIME type not in allow-list — skipping",
                    extra={
                        "component": "crawler.downloader",
                        "details": {
                            "url": normalized,
                            "content_type": content_type,
                        },
                    },
                )
                _m_done("mime_rejected")
                return None

            # ── stream body to disk ───────────────────────────────────────────
            filename = _safe_filename(response.url or normalized, content_type)
            path = RAW_DIR / filename
            bytes_written = 0

            with open(path, "wb") as fh:
                for chunk in response.iter_content(chunk_size=_CHUNK_SIZE):
                    # Mid-stream cancellation — checked between chunks.
                    if cancel_event is not None and cancel_event.is_set():
                        log.info(
                            "Download cancelled mid-stream",
                            extra={
                                "component": "crawler.downloader",
                                "details": {"url": normalized},
                            },
                        )
                        _m_done("cancelled")
                        return None
                    if chunk:
                        fh.write(chunk)
                        bytes_written += len(chunk)
                        if bytes_written > MAX_RESPONSE_BYTES:
                            log.warning(
                                "Response body exceeds size cap — aborting",
                                extra={
                                    "component": "crawler.downloader",
                                    "details": {
                                        "url": normalized,
                                        "limit_bytes": MAX_RESPONSE_BYTES,
                                    },
                                },
                            )
                            _m_done("size_exceeded")
                            return None

            elapsed = time.monotonic() - t0
            _m_done("success")
            _m_duration(elapsed)
            _m_bytes(bytes_written)

            final_url = normalize_url(response.url or normalized)

            # ── update ETag cache for future incremental requests ─────────
            # Key by the *request* URL (``normalized``), not the post-redirect
            # ``final_url``, so the next crawl's lookup — which also uses the
            # request URL — hits the cache even when the URL redirects.
            if etag_cache is not None:
                etag_cache.update(
                    normalized,
                    etag=response.headers.get("ETag"),
                    last_modified=response.headers.get("Last-Modified"),
                )

            log.info(
                "Download complete",
                extra={
                    "component": "crawler.downloader",
                    "details": {
                        "url": final_url,
                        "status_code": response.status_code,
                        "bytes": bytes_written,
                        "elapsed_s": round(elapsed, 3),
                        "content_type": content_type,
                        "user_agent": ua,
                        "attempt": attempt + 1,
                    },
                },
            )

            return DownloadResult(
                url=final_url,
                path=path,
                content_type=content_type,
                file_size=path.stat().st_size,
                status_code=response.status_code,
            )

        except requests.exceptions.RequestException as exc:
            classification = _classify_exception(exc)

            if classification == "fatal":
                log.warning(
                    "Non-retryable exception during download",
                    extra={
                        "component": "crawler.downloader",
                        "details": {
                            "url": normalized,
                            "error": str(exc),
                            "type": type(exc).__name__,
                        },
                    },
                )
                _m_done("request_error")
                return None

            # retryable network error
            backoff = min(_BACKOFF_MAX, _BACKOFF_BASE * (2 ** attempt))
            log.info(
                "Retryable network error — will retry",
                extra={
                    "component": "crawler.downloader",
                    "details": {
                        "url": normalized,
                        "error": str(exc),
                        "type": type(exc).__name__,
                        "attempt": attempt + 1,
                        "delay_s": round(backoff, 2),
                    },
                },
            )
            _m_retry(type(exc).__name__)
            last_error = exc
            if attempt + 1 < max(1, retries):
                time.sleep(backoff)

    # All retries exhausted.
    elapsed = time.monotonic() - t0
    _m_done("failure")
    _m_duration(elapsed)
    log.error(
        "Download failed after all retries",
        extra={
            "component": "crawler.downloader",
            "details": {
                "url": normalized,
                "retries": retries,
                "last_error": str(last_error),
            },
        },
    )
    return None


def download_pdf(url: str, timeout: int = 30) -> Path | None:
    """Backward-compatible helper that returns only the downloaded :class:`Path`."""
    try:
        result = download_file(url, timeout=timeout)
        return result.path if result else None
    except Exception as exc:
        _logger().error(
            "download_pdf error",
            extra={
                "component": "crawler.downloader",
                "details": {"url": url, "error": str(exc)},
            },
        )
        return None
