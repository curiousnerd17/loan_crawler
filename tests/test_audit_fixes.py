"""Regression tests for the High/Medium severity audit fixes.

Covers:
* H1 — pipeline offloads blocking work off the reactor thread.
* H2 — SSRF protection re-validates every redirect hop.
* M1 — incremental crawling (ETag/304) and frontier persistence are wired in.
* M2 — document downloads are polite (per-domain throttle + robots).
* M3 — per-item DB commits are batched (deferred log commits).
* M4 — session-per-thread (scoped_session) + cleanup.
* M5 — the PDF pipeline is decomposed into testable stages.
"""

from __future__ import annotations

import importlib
import os

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker

import crawler.downloader as downloader
import crawler.pipelines as pipelines
from crawler.downloader import _DomainRateLimiter, _safe_get, _SSRFRedirectError, download_file
from crawler.pipelines import DocumentPipeline
from crawler.structured_logging import log_event
from database import models
from database import session as db_session


def setup_in_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    db_session.engine = engine
    db_session.SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db_session.init_db()


class _Resp:
    """Minimal stand-in for a streamed requests.Response."""

    def __init__(self, status_code, headers=None, url=None, body=b""):
        self.status_code = status_code
        self.headers = headers or {}
        self.url = url
        self._body = body

    def close(self):
        pass

    def iter_content(self, chunk_size=1):
        if self._body:
            yield self._body


# --------------------------------------------------------------------------- #
# H1 — reactor offload
# --------------------------------------------------------------------------- #


class TestH1ReactorOffload:
    def test_offload_is_none_without_running_reactor(self):
        # No Twisted reactor is running under pytest → run synchronously.
        assert DocumentPipeline()._offload_to_thread() is None

    def test_process_item_runs_sync_and_returns_item(self, monkeypatch):
        p = DocumentPipeline()
        p.db = MagicMock()
        monkeypatch.setattr(p, "_offload_to_thread", lambda: None)
        monkeypatch.setattr(p, "_process_item_safe", lambda item, spider: item)
        item = {"url": "http://x/a", "document_type": "KFS"}
        assert p.process_item(item, None) is item

    def test_process_item_offloads_when_reactor_available(self, monkeypatch):
        p = DocumentPipeline()
        p.db = MagicMock()
        captured = {}

        def fake_defer(fn, item, spider):
            captured["fn"] = fn
            captured["item"] = item
            return "DEFERRED"

        monkeypatch.setattr(p, "_offload_to_thread", lambda: fake_defer)
        result = p.process_item({"pdf": "http://x/a.pdf"}, "spider")
        assert result == "DEFERRED"
        # The deferred callable is the blocking worker, not process_item itself.
        assert captured["fn"] == p._process_item_blocking


# --------------------------------------------------------------------------- #
# H2 — SSRF re-validation on redirects
# --------------------------------------------------------------------------- #


class TestH2RedirectSSRF:
    def test_safe_get_blocks_redirect_to_private_host(self, monkeypatch):
        monkeypatch.setattr(downloader, "_is_ssrf_target", lambda host: host == "127.0.0.1")
        sess = MagicMock()
        sess.get = lambda url, **kw: _Resp(302, {"location": "http://127.0.0.1/secret"})
        with pytest.raises(_SSRFRedirectError):
            _safe_get(sess, "http://public.example/x", timeout=(1, 1), headers={})

    def test_safe_get_follows_public_redirect(self, monkeypatch):
        monkeypatch.setattr(downloader, "_is_ssrf_target", lambda host: False)

        def get(url, **kw):
            if "final" in url:
                return _Resp(200, {})
            return _Resp(302, {"location": "http://public.example/final"})

        sess = MagicMock()
        sess.get = get
        resp = _safe_get(sess, "http://public.example/x", timeout=(1, 1), headers={})
        assert resp.status_code == 200

    def test_safe_get_raises_on_redirect_loop(self, monkeypatch):
        monkeypatch.setattr(downloader, "_is_ssrf_target", lambda host: False)
        sess = MagicMock()
        sess.get = lambda url, **kw: _Resp(302, {"location": "http://public.example/loop"})
        with pytest.raises(downloader.requests.exceptions.TooManyRedirects):
            _safe_get(sess, "http://public.example/loop", timeout=(1, 1), headers={}, max_redirects=3)

    def test_download_file_returns_none_on_redirect_ssrf(self, monkeypatch):
        monkeypatch.setattr(downloader, "_is_ssrf_target", lambda host: False)  # initial host ok

        def boom(*a, **k):
            raise _SSRFRedirectError("http://169.254.169.254/latest/meta-data/")

        monkeypatch.setattr(downloader, "_safe_get", boom)
        assert download_file("http://example.com/a.pdf", retries=1) is None


# --------------------------------------------------------------------------- #
# M1 — incremental crawling + frontier persistence wired in
# --------------------------------------------------------------------------- #


class TestM1Incremental:
    def test_download_document_sends_conditional_and_polite_kwargs(self, monkeypatch):
        p = DocumentPipeline()
        sentinel_cache = object()
        p.etag_cache = sentinel_cache
        p._download_delay = 2.5
        captured = {}

        def fake_download(url, **kwargs):
            captured.update(url=url, **kwargs)
            return "RESULT"

        monkeypatch.setattr(pipelines, "download_file", fake_download)
        assert p._download_document("http://x/a.pdf") == "RESULT"
        assert captured["etag_cache"] is sentinel_cache
        assert captured["check_robots"] is True
        assert captured["domain_delay"] == 2.5

    def test_unchanged_304_short_circuits(self, monkeypatch):
        p = DocumentPipeline()
        p.db = MagicMock()
        monkeypatch.setattr(pipelines, "log_event", MagicMock())
        doc = MagicMock(id=7)
        p._record_unchanged(doc, "http://x/a.pdf")
        assert doc.status == "unchanged"
        p.db.commit.assert_called_once()

    def test_dupefilter_is_persistent(self):
        from crawler.scrapy_settings import SCRAPY_SETTINGS

        assert SCRAPY_SETTINGS["DUPEFILTER_CLASS"].endswith("PersistentDupeFilter")

    def test_jobdir_is_opt_in_via_env(self, monkeypatch):
        from crawler import scrapy_settings

        # Absent by default.
        monkeypatch.delenv("CRAWL_JOBDIR", raising=False)
        importlib.reload(scrapy_settings)
        assert "JOBDIR" not in scrapy_settings.SCRAPY_SETTINGS

        # Enabled when the env var is set.
        monkeypatch.setenv("CRAWL_JOBDIR", "storage/jobtest")
        importlib.reload(scrapy_settings)
        assert scrapy_settings.SCRAPY_SETTINGS.get("JOBDIR") == "storage/jobtest"

        # Restore clean module state for other tests.
        monkeypatch.delenv("CRAWL_JOBDIR", raising=False)
        importlib.reload(scrapy_settings)


# --------------------------------------------------------------------------- #
# L3 — ETag cache key is consistent across redirects
# --------------------------------------------------------------------------- #


class TestL3EtagRedirectKeying:
    def test_redirecting_url_hits_conditional_get_on_second_crawl(self, tmp_path, monkeypatch):
        """A redirecting request URL must still get a conditional GET next time.

        Flow: (1) request URL redirects to a final URL, (2) the first request
        stores the ETag, (3) the second request sends If-None-Match, (4) the
        server returns 304, (5) DownloadResult.unchanged is True.
        """
        monkeypatch.setattr(downloader, "_is_ssrf_target", lambda host: False)
        cache = downloader.ETagCache(path=tmp_path / "etag.json")

        request_url = "http://bank.example/doc.pdf"
        final_url = "http://cdn.bank.example/doc-v1.pdf"
        sent = []  # (url, headers) for every GET issued
        state = {"first_crawl": True}

        def fake_get(url, **kw):
            sent.append((url, dict(kw.get("headers") or {})))
            if state["first_crawl"]:
                if "cdn" not in url:  # request URL → redirect to final URL
                    return _Resp(302, {"location": final_url}, url=url)
                return _Resp(  # final URL → 200 with an ETag
                    200,
                    {"content-type": "application/pdf", "ETag": '"v1"'},
                    url=final_url,
                    body=b"%PDF-1.4 data",
                )
            return _Resp(304, {}, url=url)  # second crawl → 304 (no redirect)

        monkeypatch.setattr(downloader, "_session", SimpleNamespace(get=fake_get))

        # (1)+(2) First crawl: follows redirect, downloads, stores the ETag.
        r1 = download_file(request_url, retries=1, etag_cache=cache)
        assert r1 is not None and r1.unchanged is False
        # Stored under the *request* URL key, not the post-redirect final URL.
        assert cache.get(downloader.normalize_url(request_url)).get("etag") == '"v1"'
        assert "etag" not in cache.get(downloader.normalize_url(final_url))

        # (3)+(4)+(5) Second crawl: conditional GET → 304 → unchanged.
        state["first_crawl"] = False
        sent.clear()
        r2 = download_file(request_url, retries=1, etag_cache=cache)

        request_headers = next(h for (u, h) in sent if "cdn" not in u)
        assert request_headers.get("If-None-Match") == '"v1"'
        assert r2 is not None
        assert r2.unchanged is True
        assert r2.status_code == 304


# --------------------------------------------------------------------------- #
# M2 — politeness: per-domain throttle + robots
# --------------------------------------------------------------------------- #


class TestM2Politeness:
    def test_no_sleep_on_first_request(self, monkeypatch):
        slept = []
        monkeypatch.setattr(downloader.time, "sleep", lambda s: slept.append(s))
        _DomainRateLimiter().acquire("a.com", 5.0)
        assert slept == []

    def test_sleeps_on_second_request_same_domain(self, monkeypatch):
        slept = []
        monkeypatch.setattr(downloader.time, "sleep", lambda s: slept.append(s))
        rl = _DomainRateLimiter()
        rl.acquire("a.com", 5.0)
        rl.acquire("a.com", 5.0)
        assert slept and slept[0] > 0

    def test_zero_delay_is_noop(self, monkeypatch):
        slept = []
        monkeypatch.setattr(downloader.time, "sleep", lambda s: slept.append(s))
        rl = _DomainRateLimiter()
        rl.acquire("a.com", 0.0)
        rl.acquire("a.com", 0.0)
        assert slept == []

    def test_distinct_domains_do_not_throttle_each_other(self, monkeypatch):
        slept = []
        monkeypatch.setattr(downloader.time, "sleep", lambda s: slept.append(s))
        rl = _DomainRateLimiter()
        rl.acquire("a.com", 5.0)
        rl.acquire("b.com", 5.0)
        assert slept == []

    def test_download_file_invokes_rate_limiter(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            downloader._domain_rate_limiter, "acquire", lambda domain, delay: calls.append((domain, delay))
        )
        monkeypatch.setattr(downloader, "_is_ssrf_target", lambda host: False)
        monkeypatch.setattr(
            downloader, "_safe_get",
            lambda *a, **k: (_ for _ in ()).throw(downloader.requests.exceptions.ConnectionError()),
        )
        download_file("http://example.com/a.pdf", retries=1, domain_delay=2.0)
        assert calls and calls[0][1] == 2.0

    def test_robots_fetch_does_not_follow_redirects(self, monkeypatch):
        captured = {}

        def fake_get(url, **kw):
            captured.update(kw)
            return _Resp(301, {})

        monkeypatch.setattr(downloader.requests, "get", fake_get)
        parser = downloader.RobotsCache()._fetch("http://x/robots.txt")
        assert captured.get("allow_redirects") is False
        # A redirecting robots.txt is treated as absent → fail-open.
        assert parser.can_fetch("*", "http://x/anything") is True


# --------------------------------------------------------------------------- #
# M3 — commit batching
# --------------------------------------------------------------------------- #


class TestM3CommitBatching:
    def test_log_event_commit_false_does_not_commit(self):
        db = MagicMock()
        log_event(db, "evt", "msg", commit=False)
        db.add.assert_called_once()
        db.commit.assert_not_called()

    def test_log_event_commits_by_default(self):
        db = MagicMock()
        log_event(db, "evt", "msg")
        db.commit.assert_called_once()

    def test_happy_path_defers_all_log_commits(self, tmp_path, monkeypatch):
        _run_full_pdf_pipeline(tmp_path, monkeypatch)
        # Every log_event emitted while processing the item must defer its commit
        # so the whole item is written in one transaction.
        assert _LOG_COMMIT_FLAGS, "expected log events during processing"
        assert all(flag is False for flag in _LOG_COMMIT_FLAGS)


# --------------------------------------------------------------------------- #
# M4 — session-per-thread
# --------------------------------------------------------------------------- #


class TestM4ThreadSafety:
    def test_db_is_scoped_session(self):
        setup_in_memory_db()
        p = DocumentPipeline()
        p.open_spider(None)
        assert isinstance(p.db, scoped_session)
        p.db.remove()

    def test_scoped_session_is_distinct_per_thread(self):
        setup_in_memory_db()
        p = DocumentPipeline()
        p.open_spider(None)
        other = {}

        def grab():
            other["session"] = p.db()
            p.db.remove()

        t = threading.Thread(target=grab)
        t.start()
        t.join()
        assert other["session"] is not p.db()
        p.db.remove()

    def test_analytics_lock_present(self):
        setup_in_memory_db()
        p = DocumentPipeline()
        p.open_spider(None)
        assert hasattr(p._analytics_lock, "acquire")
        assert hasattr(p._analytics_lock, "release")
        p.db.remove()

    def test_blocking_removes_session_in_finally(self, monkeypatch):
        p = DocumentPipeline()
        p.db = MagicMock()
        monkeypatch.setattr(p, "_process_item_safe", lambda item, spider: item)
        p._process_item_blocking({"pdf": "http://x/a.pdf"}, None)
        p.db.remove.assert_called_once()


# --------------------------------------------------------------------------- #
# M5 — pipeline decomposition
# --------------------------------------------------------------------------- #


class TestM5Decomposition:
    def test_decomposed_helpers_exist(self):
        for name in (
            "_download_document",
            "_record_download_failure",
            "_record_unchanged",
            "_reuse_existing_version",
            "_analyze_document",
            "_persist_version",
            "_persist_intelligence",
            "_finalize",
            "_extract_merged_clauses",
        ):
            assert callable(getattr(DocumentPipeline, name))

    def test_reuse_existing_version_false_when_absent(self):
        p = DocumentPipeline()
        p.db = MagicMock()
        p.db.query.return_value.filter_by.return_value.first.return_value = None
        assert p._reuse_existing_version(MagicMock(id=1), "sha") is False
        p.db.commit.assert_not_called()

    def test_reuse_existing_version_true_when_present(self, monkeypatch):
        p = DocumentPipeline()
        p.db = MagicMock()
        existing = MagicMock(id=99)
        p.db.query.return_value.filter_by.return_value.first.return_value = existing
        monkeypatch.setattr(pipelines, "log_event", MagicMock())
        doc = MagicMock(id=1)
        assert p._reuse_existing_version(doc, "sha") is True
        assert doc.current_version_id == 99
        assert doc.status == "unchanged"
        p.db.commit.assert_called_once()

    def test_record_download_failure_sets_status_and_commits_once(self, monkeypatch):
        p = DocumentPipeline()
        p.db = MagicMock()
        monkeypatch.setattr(pipelines, "log_event", MagicMock())
        doc = MagicMock(id=1)
        p._record_download_failure(doc, "http://x/a.pdf")
        assert doc.status == "download_failed"
        p.db.commit.assert_called_once()


# --------------------------------------------------------------------------- #
# Shared happy-path harness for the M3 batching test
# --------------------------------------------------------------------------- #

_LOG_COMMIT_FLAGS: list = []


def _run_full_pdf_pipeline(tmp_path, monkeypatch):
    """Drive a single PDF item through the real (decomposed) pipeline with fakes."""
    _LOG_COMMIT_FLAGS.clear()
    setup_in_memory_db()

    fake_file = tmp_path / "doc.pdf"
    fake_file.write_text("PDF_BINARY_PLACEHOLDER")

    monkeypatch.setattr(
        pipelines, "download_file",
        lambda url, **kwargs: SimpleNamespace(
            path=fake_file, file_size=1234, content_type="application/pdf", unchanged=False
        ),
    )

    fake_pages = [
        {"page_number": 1, "text": "Interest Rate: 12%\nProcessing Fee: Rs. 1,000"},
        {"page_number": 2, "text": "Prepayment charge: Rs. 5000\nRecovery clause applies."},
    ]

    class FakeExtraction:
        def __init__(self):
            self.raw_text = "\n".join(p["text"] for p in fake_pages)
            self.page_count = len(fake_pages)
            self.pages = fake_pages
            self.extraction_method = "fake"

    monkeypatch.setattr(pipelines, "extract_pdf", lambda path: FakeExtraction())
    monkeypatch.setattr(pipelines, "ocr_pdf", lambda path: None)
    monkeypatch.setattr(pipelines, "file_sha256", lambda path: "sha-test-123")
    monkeypatch.setattr(pipelines, "text_fingerprint", lambda text: "fp-test-123")

    real_log_event = pipelines.log_event

    def recording_log_event(db, *args, **kwargs):
        _LOG_COMMIT_FLAGS.append(kwargs.get("commit", True))
        return real_log_event(db, *args, **kwargs)

    monkeypatch.setattr(pipelines, "log_event", recording_log_event)

    pipeline = DocumentPipeline()
    pipeline.open_spider(None)
    pipeline._process_pdf_item({"pdf": "http://example.com/doc.pdf", "document_type": "loan_agreement"})
    pipeline.db.remove()
