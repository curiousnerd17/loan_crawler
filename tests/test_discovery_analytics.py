"""Tests for the Discovery Layer improvements:
- CrawlAnalytics (analytics.py)
- detect_language (language_detection.py)
- sniff_mime / verify_mime (mime_utils.py)
- PersistentDupeFilter (dupefilters.py)
- ETagCache + conditional GET (downloader.py)
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _patch_raw_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect all file writes to a temp dir."""
    import crawler.downloader as dl

    monkeypatch.setattr(dl, "RAW_DIR", tmp_path)


# ═══════════════════════════════════════════════════════════════════════════════
# 1. Language Detection
# ═══════════════════════════════════════════════════════════════════════════════


class TestDetectLanguage:
    def setup_method(self):
        from crawler.language_detection import detect_language

        self.detect = detect_language

    def test_english_text_returns_en(self):
        text = "This is a key fact statement document for home loan borrowers."
        assert self.detect(text) == "en"

    def test_none_returns_en(self):
        assert self.detect(None) == "en"

    def test_empty_string_returns_en(self):
        assert self.detect("") == "en"

    def test_whitespace_only_returns_en(self):
        assert self.detect("   \n\t  ") == "en"

    def test_devanagari_heavy_text_returns_hi(self):
        # Paste a Devanagari-heavy string (Hindi characters from Unicode block)
        hindi = "यह एक महत्वपूर्ण दस्तावेज़ है। " * 30
        result = self.detect(hindi)
        assert result == "hi"

    def test_minimal_devanagari_stays_en(self):
        # Only a few Devanagari chars — below the 15% threshold
        text = "home loan document " * 50 + "हिंदी"
        # predominantly ASCII → should stay en (or at least not hi)
        result = self.detect(text)
        # ratio of Devanagari is tiny → en expected
        assert result == "en"

    def test_sample_size_limits_processing(self):
        # Even with a huge string, should not raise or take excessive time
        big = "A" * 1_000_000
        result = self.detect(big, sample_size=100)
        assert result == "en"

    def test_return_type_is_str(self):
        assert isinstance(self.detect("hello"), str)


# ═══════════════════════════════════════════════════════════════════════════════
# 2. MIME Utilities
# ═══════════════════════════════════════════════════════════════════════════════


class TestSniffMime:
    def setup_method(self):
        from crawler.mime_utils import sniff_mime

        self.sniff = sniff_mime

    def _write(self, tmp_path: Path, data: bytes, name: str = "file.bin") -> Path:
        p = tmp_path / name
        p.write_bytes(data)
        return p

    def test_pdf_magic(self, tmp_path):
        p = self._write(tmp_path, b"%PDF-1.4 rest of file", "doc.pdf")
        assert self.sniff(p) == "application/pdf"

    def test_ole2_magic(self, tmp_path):
        p = self._write(tmp_path, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8, "old.doc")
        assert self.sniff(p) == "application/msword"

    def test_zip_magic_generic(self, tmp_path):
        p = self._write(tmp_path, b"PK\x03\x04" + b"\x00" * 12, "archive.zip")
        assert self.sniff(p) == "application/zip"

    def test_docx_extension_overrides_zip_mime(self, tmp_path):
        p = self._write(tmp_path, b"PK\x03\x04" + b"\x00" * 12, "word.docx")
        assert self.sniff(p) == (
            "application/vnd.openxmlformats-officedocument"
            ".wordprocessingml.document"
        )

    def test_xlsx_extension_overrides_zip_mime(self, tmp_path):
        p = self._write(tmp_path, b"PK\x03\x04" + b"\x00" * 12, "sheet.xlsx")
        assert self.sniff(p) == (
            "application/vnd.openxmlformats-officedocument"
            ".spreadsheetml.sheet"
        )

    def test_unknown_bytes_returns_none(self, tmp_path):
        p = self._write(tmp_path, b"\x00\x01\x02\x03\x04\x05\x06\x07")
        assert self.sniff(p) is None

    def test_nonexistent_file_returns_none(self, tmp_path):
        assert self.sniff(tmp_path / "missing.pdf") is None


class TestVerifyMime:
    def setup_method(self):
        from crawler.mime_utils import verify_mime

        self.verify = verify_mime

    def test_sniffed_wins_over_declared(self, tmp_path):
        p = tmp_path / "doc.pdf"
        p.write_bytes(b"%PDF-1.4 content")
        # Server sent octet-stream, but file is actually PDF
        assert self.verify(p, "application/octet-stream") == "application/pdf"

    def test_declared_used_when_sniff_unknown(self, tmp_path):
        p = tmp_path / "unknown.bin"
        p.write_bytes(b"\xaa\xbb\xcc\xdd")
        assert self.verify(p, "application/pdf") == "application/pdf"

    def test_fallback_to_octet_stream_when_both_unknown(self, tmp_path):
        p = tmp_path / "unknown.bin"
        p.write_bytes(b"\xaa\xbb\xcc\xdd")
        assert self.verify(p, None) == "application/octet-stream"

    def test_nonexistent_file_returns_declared(self, tmp_path):
        assert self.verify(tmp_path / "missing.pdf", "application/pdf") == "application/pdf"

    def test_nonexistent_file_fallback_octet_stream(self, tmp_path):
        assert self.verify(tmp_path / "missing.bin", None) == "application/octet-stream"


# ═══════════════════════════════════════════════════════════════════════════════
# 3. CrawlAnalytics
# ═══════════════════════════════════════════════════════════════════════════════


class TestCrawlAnalytics:
    def setup_method(self):
        from crawler.analytics import CrawlAnalytics

        self.CrawlAnalytics = CrawlAnalytics

    def _make(self, domains=None):
        return self.CrawlAnalytics(
            registry_domains=frozenset(domains or [])
        )

    # ── record_page ──────────────────────────────────────────────────────────

    def test_record_page_increments_count(self):
        a = self._make()
        a.record_page("sbi.co.in")
        a.record_page("sbi.co.in")
        a.record_page("hdfc.com")
        assert a._pages_crawled == 3

    def test_record_page_tracks_language(self):
        a = self._make()
        a.record_page("sbi.co.in", language="en")
        a.record_page("sbi.co.in", language="hi")
        a.record_page("hdfc.com", language="en")
        assert a._language_dist["en"] == 2
        assert a._language_dist["hi"] == 1

    # ── record_discovery ─────────────────────────────────────────────────────

    def test_record_discovery_counts_doc_type(self):
        a = self._make()
        a.record_discovery(domain="sbi.co.in", doc_type="KFS", confidence=0.95)
        a.record_discovery(domain="sbi.co.in", doc_type="MITC", confidence=0.88)
        a.record_discovery(domain="hdfc.com", doc_type="KFS", confidence=0.92)
        assert a._docs_by_type["KFS"] == 2
        assert a._docs_by_type["MITC"] == 1

    def test_record_discovery_none_doc_type_still_tracks_confidence(self):
        a = self._make()
        a.record_discovery(domain="sbi.co.in", doc_type=None, confidence=0.50)
        assert a._confidence_dist["low"] == 1
        assert a._confidence_n == 1

    def test_confidence_bucket_high(self):
        a = self._make()
        a.record_discovery(domain="x.com", doc_type="KFS", confidence=0.95)
        assert a._confidence_dist["high"] == 1

    def test_confidence_bucket_medium(self):
        a = self._make()
        a.record_discovery(domain="x.com", doc_type="KFS", confidence=0.80)
        assert a._confidence_dist["medium"] == 1

    def test_confidence_bucket_low(self):
        a = self._make()
        a.record_discovery(domain="x.com", doc_type="KFS", confidence=0.60)
        assert a._confidence_dist["low"] == 1

    # ── record_product ───────────────────────────────────────────────────────

    def test_record_product(self):
        a = self._make()
        a.record_product("Home Loan")
        a.record_product("Home Loan")
        a.record_product("Personal Loan")
        assert a._docs_by_product["Home Loan"] == 2
        assert a._docs_by_product["Personal Loan"] == 1

    def test_record_product_empty_string_ignored(self):
        a = self._make()
        a.record_product("")
        assert not a._docs_by_product

    # ── institution_coverage ─────────────────────────────────────────────────

    def test_institution_coverage_empty_registry(self):
        a = self._make(domains=[])
        cov = a.institution_coverage()
        assert cov["covered"] == 0
        assert cov["total"] == 0
        assert cov["pct"] == 0.0

    def test_institution_coverage_full(self):
        a = self._make(domains=["sbi.co.in", "hdfc.com"])
        a.record_discovery(domain="sbi.co.in", doc_type="KFS", confidence=0.9)
        a.record_discovery(domain="hdfc.com", doc_type="MITC", confidence=0.85)
        cov = a.institution_coverage()
        assert cov["covered"] == 2
        assert cov["pct"] == 100.0
        assert cov["missing_domains"] == []

    def test_institution_coverage_partial(self):
        a = self._make(domains=["sbi.co.in", "hdfc.com", "icici.com"])
        a.record_discovery(domain="sbi.co.in", doc_type="KFS", confidence=0.9)
        cov = a.institution_coverage()
        assert cov["covered"] == 1
        assert cov["total"] == 3
        assert "hdfc.com" in cov["missing_domains"]
        assert "icici.com" in cov["missing_domains"]

    def test_institution_coverage_unknown_domain_not_counted(self):
        a = self._make(domains=["sbi.co.in"])
        a.record_discovery(domain="unknown.example.com", doc_type="KFS", confidence=0.9)
        cov = a.institution_coverage()
        # unknown.example.com is NOT in registry → covered == 0
        assert cov["covered"] == 0

    # ── document_type_coverage ───────────────────────────────────────────────

    def test_document_type_coverage_empty(self):
        from crawler.analytics import ALL_DOCUMENT_TYPES

        a = self._make()
        cov = a.document_type_coverage()
        assert cov["found_types"] == []
        assert set(cov["missing_types"]) == ALL_DOCUMENT_TYPES

    def test_document_type_coverage_partial(self):
        a = self._make()
        a.record_discovery(domain="sbi.co.in", doc_type="KFS", confidence=0.9)
        a.record_discovery(domain="hdfc.com", doc_type="KFS", confidence=0.85)
        a.record_discovery(domain="sbi.co.in", doc_type="MITC", confidence=0.82)
        cov = a.document_type_coverage()
        assert "KFS" in cov["found_types"]
        assert "MITC" in cov["found_types"]
        assert cov["institution_count_per_type"]["KFS"] == 2  # both domains
        assert cov["institution_count_per_type"]["MITC"] == 1  # only sbi

    # ── product_coverage ─────────────────────────────────────────────────────

    def test_product_coverage_empty(self):
        a = self._make()
        cov = a.product_coverage()
        assert cov["total_classified"] == 0
        assert cov["by_product"] == {}

    def test_product_coverage_populated(self):
        a = self._make()
        a.record_product("Home Loan")
        a.record_product("Home Loan")
        a.record_product("MSME Loan")
        cov = a.product_coverage()
        assert cov["total_classified"] == 3
        assert cov["by_product"]["Home Loan"] == 2

    # ── generate_report ──────────────────────────────────────────────────────

    def test_generate_report_structure(self):
        a = self._make(domains=["sbi.co.in"])
        a.record_page("sbi.co.in", language="en")
        a.record_discovery(domain="sbi.co.in", doc_type="KFS", confidence=0.95)
        report = a.generate_report()
        assert "elapsed_seconds" in report
        assert "pages_crawled" in report
        assert "domains_seen" in report
        assert "documents_found" in report
        assert "average_confidence" in report
        assert "confidence_distribution" in report
        assert "language_distribution" in report
        assert "institution_coverage" in report
        assert "document_type_coverage" in report
        assert "product_coverage" in report

    def test_generate_report_elapsed_nonnegative(self):
        a = self._make()
        report = a.generate_report()
        assert report["elapsed_seconds"] >= 0.0

    def test_generate_report_average_confidence_zero_when_no_discoveries(self):
        a = self._make()
        report = a.generate_report()
        assert report["average_confidence"] == 0.0

    def test_generate_report_counts(self):
        a = self._make()
        a.record_page("sbi.co.in")
        a.record_page("hdfc.com")
        a.record_discovery(domain="sbi.co.in", doc_type="KFS", confidence=0.9)
        a.record_discovery(domain="sbi.co.in", doc_type="MITC", confidence=0.8)
        report = a.generate_report()
        assert report["pages_crawled"] == 2
        assert report["domains_seen"] == 2
        assert report["documents_found"] == 2


# ═══════════════════════════════════════════════════════════════════════════════
# 4. PersistentDupeFilter
# ═══════════════════════════════════════════════════════════════════════════════


def _make_request(url: str, method: str = "GET") -> MagicMock:
    req = MagicMock()
    req.url = url
    req.method = method
    return req


class TestPersistentDupeFilter:
    def setup_method(self):
        from crawler.dupefilters import PersistentDupeFilter

        self.PersistentDupeFilter = PersistentDupeFilter

    def test_in_memory_dedup_works(self, tmp_path):
        f = self.PersistentDupeFilter(path=str(tmp_path))
        req = _make_request("https://example.com/doc.pdf")
        assert f.request_seen(req) is False
        assert f.request_seen(req) is True

    def test_different_urls_not_dupes(self, tmp_path):
        f = self.PersistentDupeFilter(path=str(tmp_path))
        assert f.request_seen(_make_request("https://example.com/a.pdf")) is False
        assert f.request_seen(_make_request("https://example.com/b.pdf")) is False

    def test_close_persists_to_file(self, tmp_path):
        f = self.PersistentDupeFilter(path=str(tmp_path))
        f.request_seen(_make_request("https://example.com/doc.pdf"))
        f.close()
        seen_file = tmp_path / "requests.seen"
        assert seen_file.exists()
        data = json.loads(seen_file.read_text())
        assert isinstance(data, list)
        assert len(data) == 1

    def test_open_loads_persisted_fingerprints(self, tmp_path):
        # First run: visit a URL and save
        f1 = self.PersistentDupeFilter(path=str(tmp_path))
        f1.request_seen(_make_request("https://example.com/doc.pdf"))
        f1.close()

        # Second run: same URL should already be seen
        f2 = self.PersistentDupeFilter(path=str(tmp_path))
        f2.open()
        assert f2.request_seen(_make_request("https://example.com/doc.pdf")) is True

    def test_open_with_no_file_starts_fresh(self, tmp_path):
        f = self.PersistentDupeFilter(path=str(tmp_path))
        f.open()  # no file → no crash, starts with empty set
        assert f.fingerprints == set()

    def test_open_with_corrupt_file_starts_fresh(self, tmp_path):
        (tmp_path / "requests.seen").write_text("not valid json")
        f = self.PersistentDupeFilter(path=str(tmp_path))
        f.open()  # should not raise
        assert f.fingerprints == set()

    def test_no_path_no_persistence(self, tmp_path):
        f = self.PersistentDupeFilter(path=None)
        f.request_seen(_make_request("https://example.com/doc.pdf"))
        f.close()  # should not raise or write anything
        assert not (tmp_path / "requests.seen").exists()

    def test_from_settings_reads_jobdir(self, tmp_path):
        settings = MagicMock()
        settings.get.return_value = str(tmp_path)
        settings.getbool.return_value = False
        f = self.PersistentDupeFilter.from_settings(settings)
        assert f._seen_path == tmp_path / "requests.seen"

    def test_from_settings_no_jobdir_gives_none_path(self):
        settings = MagicMock()
        settings.get.return_value = None
        settings.getbool.return_value = False
        f = self.PersistentDupeFilter.from_settings(settings)
        assert f._seen_path is None

    def test_new_urls_added_after_resume(self, tmp_path):
        """Fingerprints from both runs should be persisted after second close."""
        f1 = self.PersistentDupeFilter(path=str(tmp_path))
        f1.request_seen(_make_request("https://example.com/a.pdf"))
        f1.close()

        f2 = self.PersistentDupeFilter(path=str(tmp_path))
        f2.open()
        f2.request_seen(_make_request("https://example.com/b.pdf"))
        f2.close()

        f3 = self.PersistentDupeFilter(path=str(tmp_path))
        f3.open()
        assert f3.request_seen(_make_request("https://example.com/a.pdf")) is True
        assert f3.request_seen(_make_request("https://example.com/b.pdf")) is True


# ═══════════════════════════════════════════════════════════════════════════════
# 5. ETagCache
# ═══════════════════════════════════════════════════════════════════════════════


class TestETagCache:
    def setup_method(self):
        from crawler.downloader import ETagCache

        self.ETagCache = ETagCache

    def test_get_returns_empty_for_unknown_url(self, tmp_path):
        c = self.ETagCache(path=tmp_path / "etags.json")
        assert c.get("https://example.com/doc.pdf") == {}

    def test_update_and_get(self, tmp_path):
        c = self.ETagCache(path=tmp_path / "etags.json")
        c.update("https://example.com/doc.pdf", etag='"abc123"', last_modified=None)
        result = c.get("https://example.com/doc.pdf")
        assert result["etag"] == '"abc123"'
        assert "last_modified" not in result

    def test_update_last_modified_only(self, tmp_path):
        c = self.ETagCache(path=tmp_path / "etags.json")
        c.update(
            "https://example.com/doc.pdf",
            etag=None,
            last_modified="Wed, 01 Jan 2025 00:00:00 GMT",
        )
        result = c.get("https://example.com/doc.pdf")
        assert "last_modified" in result
        assert "etag" not in result

    def test_update_both_values(self, tmp_path):
        c = self.ETagCache(path=tmp_path / "etags.json")
        c.update(
            "https://example.com/doc.pdf",
            etag='"xyz"',
            last_modified="Fri, 01 Jan 2021 00:00:00 GMT",
        )
        result = c.get("https://example.com/doc.pdf")
        assert result["etag"] == '"xyz"'
        assert result["last_modified"] == "Fri, 01 Jan 2021 00:00:00 GMT"

    def test_update_with_neither_value_is_noop(self, tmp_path):
        c = self.ETagCache(path=tmp_path / "etags.json")
        c.update("https://example.com/doc.pdf", etag=None, last_modified=None)
        assert c.get("https://example.com/doc.pdf") == {}

    def test_save_and_reload(self, tmp_path):
        path = tmp_path / "etags.json"
        c1 = self.ETagCache(path=path)
        c1.update("https://example.com/doc.pdf", etag='"abc"', last_modified=None)
        c1.save()

        c2 = self.ETagCache(path=path)
        assert c2.get("https://example.com/doc.pdf")["etag"] == '"abc"'

    def test_load_from_nonexistent_file_starts_empty(self, tmp_path):
        c = self.ETagCache(path=tmp_path / "missing.json")
        assert c.get("https://example.com/doc.pdf") == {}

    def test_thread_safety(self, tmp_path):
        c = self.ETagCache(path=tmp_path / "etags.json")
        errors: list[Exception] = []

        def _worker(i: int) -> None:
            try:
                url = f"https://example.com/doc{i}.pdf"
                c.update(url, etag=f'"etag-{i}"', last_modified=None)
                result = c.get(url)
                assert result.get("etag") == f'"etag-{i}"'
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []


# ═══════════════════════════════════════════════════════════════════════════════
# 6. download_file — conditional GET / 304 handling
# ═══════════════════════════════════════════════════════════════════════════════


def _mock_response(
    status: int = 200,
    content_type: str = "application/pdf",
    body: bytes = b"%PDF-1.4 test",
    headers: dict | None = None,
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.url = "https://example.com/doc.pdf"
    resp.headers = {"content-type": content_type, **(headers or {})}
    resp.iter_content = MagicMock(return_value=iter([body]))
    return resp


class TestConditionalGet:
    def setup_method(self):
        import crawler.downloader as dl

        self.dl = dl

    def test_304_returns_unchanged_result(self, tmp_path):
        cache = self.dl.ETagCache(path=tmp_path / "etags.json")
        cache.update(
            "https://example.com/doc.pdf",
            etag='"abc"',
            last_modified=None,
        )

        resp_304 = MagicMock()
        resp_304.status_code = 304
        resp_304.url = "https://example.com/doc.pdf"
        resp_304.headers = {}

        with patch.object(self.dl._session, "get", return_value=resp_304):
            result = self.dl.download_file(
                "https://example.com/doc.pdf",
                etag_cache=cache,
            )

        assert result is not None
        assert result.unchanged is True
        assert result.status_code == 304

    def test_304_sends_if_none_match_header(self, tmp_path):
        cache = self.dl.ETagCache(path=tmp_path / "etags.json")
        cache.update(
            "https://example.com/doc.pdf",
            etag='"abc123"',
            last_modified=None,
        )

        resp_304 = MagicMock()
        resp_304.status_code = 304
        resp_304.url = "https://example.com/doc.pdf"
        resp_304.headers = {}

        with patch.object(self.dl._session, "get", return_value=resp_304) as mock_get:
            self.dl.download_file(
                "https://example.com/doc.pdf",
                etag_cache=cache,
            )
        _, call_kwargs = mock_get.call_args
        sent_headers = call_kwargs.get("headers", {})
        assert sent_headers.get("If-None-Match") == '"abc123"'

    def test_304_sends_if_modified_since_header(self, tmp_path):
        cache = self.dl.ETagCache(path=tmp_path / "etags.json")
        cache.update(
            "https://example.com/doc.pdf",
            etag=None,
            last_modified="Wed, 01 Jan 2025 00:00:00 GMT",
        )

        resp_304 = MagicMock()
        resp_304.status_code = 304
        resp_304.url = "https://example.com/doc.pdf"
        resp_304.headers = {}

        with patch.object(self.dl._session, "get", return_value=resp_304) as mock_get:
            self.dl.download_file(
                "https://example.com/doc.pdf",
                etag_cache=cache,
            )
        _, call_kwargs = mock_get.call_args
        sent_headers = call_kwargs.get("headers", {})
        assert sent_headers.get("If-Modified-Since") == "Wed, 01 Jan 2025 00:00:00 GMT"

    def test_200_updates_etag_cache(self, tmp_path):
        cache = self.dl.ETagCache(path=tmp_path / "etags.json")
        resp_200 = _mock_response(
            status=200,
            headers={"ETag": '"newetag"', "Last-Modified": "Mon, 01 Jan 2024 00:00:00 GMT"},
        )

        with patch.object(self.dl._session, "get", return_value=resp_200):
            result = self.dl.download_file(
                "https://example.com/doc.pdf",
                etag_cache=cache,
            )

        assert result is not None
        assert result.unchanged is False
        stored = cache.get("https://example.com/doc.pdf")
        assert stored.get("etag") == '"newetag"'
        assert stored.get("last_modified") == "Mon, 01 Jan 2024 00:00:00 GMT"

    def test_no_etag_cache_sends_no_conditional_headers(self, tmp_path):
        resp_200 = _mock_response()

        with patch.object(self.dl._session, "get", return_value=resp_200) as mock_get:
            self.dl.download_file("https://example.com/doc.pdf", etag_cache=None)

        _, call_kwargs = mock_get.call_args
        sent_headers = call_kwargs.get("headers", {})
        assert "If-None-Match" not in sent_headers
        assert "If-Modified-Since" not in sent_headers

    def test_304_without_etag_cache_still_returns_unchanged(self, tmp_path):
        # A server could theoretically return 304 for reasons other than
        # conditional GET (e.g., a broken server).  The downloader handles
        # 304 uniformly — unchanged=True — so callers are never confused by
        # an unclassified status code regardless of whether etag_cache was set.
        resp_304 = MagicMock()
        resp_304.status_code = 304
        resp_304.url = "https://example.com/doc.pdf"
        resp_304.headers = {}

        with patch.object(self.dl._session, "get", return_value=resp_304):
            result = self.dl.download_file(
                "https://example.com/doc.pdf",
                etag_cache=None,
            )

        assert result is not None
        assert result.unchanged is True
        assert result.status_code == 304
