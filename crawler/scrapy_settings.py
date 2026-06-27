import os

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
    # PersistentDupeFilter persists the seen-URL set to <JOBDIR>/requests.seen so
    # resumed crawls do not re-fetch already-visited URLs.  With no JOBDIR it
    # behaves identically to the previous in-memory NormalizedDupeFilter, so this
    # is backward compatible; set the CRAWL_JOBDIR env var to enable resumability.
    "DUPEFILTER_CLASS": "crawler.dupefilters.PersistentDupeFilter",
    "ITEM_PIPELINES": {
        "crawler.pipelines.DocumentPipeline": 300,
    },
    "LOG_LEVEL": "INFO",
}

# Opt-in resumable crawl frontier (request queue + dupefilter persistence).
# Absent by default → unchanged behavior.
_jobdir = os.environ.get("CRAWL_JOBDIR")
if _jobdir:
    SCRAPY_SETTINGS["JOBDIR"] = _jobdir
