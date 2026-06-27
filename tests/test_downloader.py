"""
tests/test_downloader.py

Unit and integration tests for crawler.downloader.

Network is never touched: all HTTP calls are intercepted via
unittest.mock.patch.object on the module-level _session, or via
patch('requests.get') for robots.txt fetches.
"""
from __future__ import annotations

import ipaddress
import socket
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
import requests.exceptions

import crawler.downloader as dl
from crawler.downloader import (
    ALLOWED_MIME_PREFIXES,
    FATAL_STATUS_CODES,
    TRANSIENT_STATUS_CODES,
    DownloadResult,
    RobotsCache,
    _classify_exception,
    _classify_status,
    _is_allowed_mime,
    _is_ssrf_target,
    _safe_filename,
    _validate_url,
    download_file,
    download_pdf,
    robots_cache,
)


# ─────────────────────────────── helpers ──────────────────────────────────────


def _mock_response(
    status: int = 200,
    content_type: str | None = "application/pdf",
    body: bytes = b"%PDF-1.4 test content",
    url: str = "https://example.com/doc.pdf",
    retry_after: str = "",
) -> MagicMock:
    """Build a fake requests.Response that iter_content yields *body*."""
    resp = MagicMock()
    resp.status_code = status
    resp.url = url
    headers: dict[str, str] = {}
    if content_type is not None:
        headers["content-type"] = content_type
    if retry_after:
        headers["Retry-After"] = retry_after
    resp.headers = headers
    resp.iter_content = MagicMock(return_value=iter([body]))
    return resp


# Redirect every download_file call to a tmp_path so storage/raw is untouched.
@pytest.fixture(autouse=True)
def _patch_raw_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dl, "RAW_DIR", tmp_path)


# ═══════════════════════════════════════════════════════════════════════════════
# 1. _validate_url
# ═══════════════════════════════════════════════════════════════════════════════


class TestValidateUrl:
    def test_valid_http(self) -> None:
        _validate_url("http://example.com/doc.pdf")  # must not raise

    def test_valid_https(self) -> None:
        _validate_url("https://example.com/doc.pdf")  # must not raise

    def test_ftp_rejected(self) -> None:
        with pytest.raises(ValueError, match="scheme"):
            _validate_url("ftp://example.com/file.pdf")

    def test_data_uri_rejected(self) -> None:
        with pytest.raises(ValueError, match="scheme"):
            _validate_url("data:text/html,<h1>hi</h1>")

    def test_empty_url_rejected(self) -> None:
        with pytest.raises(ValueError, match="Empty"):
            _validate_url("")

    def test_missing_netloc_rejected(self) -> None:
        with pytest.raises(ValueError, match="host"):
            _validate_url("https:///path/only")

    def test_credentials_rejected(self) -> None:
        with pytest.raises(ValueError, match="Credentials"):
            _validate_url("https://user:pass@example.com/doc.pdf")


# ═══════════════════════════════════════════════════════════════════════════════
# 2. _is_ssrf_target
# ═══════════════════════════════════════════════════════════════════════════════


def _addr_info(ip: str):
    """Return a fake getaddrinfo result for a given IP string."""
    return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 0))]


class TestSsrfCheck:
    def test_loopback_blocked(self) -> None:
        with patch("socket.getaddrinfo", return_value=_addr_info("127.0.0.1")):
            assert _is_ssrf_target("localhost") is True

    def test_rfc1918_10_blocked(self) -> None:
        with patch("socket.getaddrinfo", return_value=_addr_info("10.0.0.1")):
            assert _is_ssrf_target("internal.corp") is True

    def test_rfc1918_192_168_blocked(self) -> None:
        with patch("socket.getaddrinfo", return_value=_addr_info("192.168.1.100")):
            assert _is_ssrf_target("printer.local") is True

    def test_rfc1918_172_16_blocked(self) -> None:
        with patch("socket.getaddrinfo", return_value=_addr_info("172.16.0.5")):
            assert _is_ssrf_target("db") is True

    def test_link_local_cloud_metadata_blocked(self) -> None:
        with patch("socket.getaddrinfo", return_value=_addr_info("169.254.169.254")):
            assert _is_ssrf_target("metadata.google.internal") is True

    def test_public_ip_allowed(self) -> None:
        with patch("socket.getaddrinfo", return_value=_addr_info("93.184.216.34")):
            assert _is_ssrf_target("example.com") is False

    def test_dns_failure_is_not_ssrf(self) -> None:
        # A host that fails to resolve is not treated as an SSRF target —
        # requests will surface the DNS error normally.
        with patch("socket.getaddrinfo", side_effect=socket.gaierror):
            assert _is_ssrf_target("nonexistent.invalid") is False

    def test_empty_hostname_safe(self) -> None:
        assert _is_ssrf_target("") is False

    def test_ipv6_loopback_blocked(self) -> None:
        info = [(socket.AF_INET6, socket.SOCK_STREAM, 0, "", ("::1", 0, 0, 0))]
        with patch("socket.getaddrinfo", return_value=info):
            assert _is_ssrf_target("::1") is True


# ═══════════════════════════════════════════════════════════════════════════════
# 3. _is_allowed_mime
# ═══════════════════════════════════════════════════════════════════════════════


class TestMimeCheck:
    def test_pdf_allowed(self) -> None:
        assert _is_allowed_mime("application/pdf") is True

    def test_pdf_with_charset_allowed(self) -> None:
        assert _is_allowed_mime("application/pdf; charset=utf-8") is True

    def test_octet_stream_allowed(self) -> None:
        assert _is_allowed_mime("application/octet-stream") is True

    def test_html_allowed(self) -> None:
        assert _is_allowed_mime("text/html; charset=utf-8") is True

    def test_docx_allowed(self) -> None:
        ct = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        assert _is_allowed_mime(ct) is True

    def test_image_jpeg_rejected(self) -> None:
        assert _is_allowed_mime("image/jpeg") is False

    def test_image_png_rejected(self) -> None:
        assert _is_allowed_mime("image/png") is False

    def test_audio_rejected(self) -> None:
        assert _is_allowed_mime("audio/mpeg") is False

    def test_video_rejected(self) -> None:
        assert _is_allowed_mime("video/mp4") is False

    def test_executable_rejected(self) -> None:
        assert _is_allowed_mime("application/x-msdownload") is False

    def test_none_allowed(self) -> None:
        # Missing Content-Type header: pass through, let pipeline decide.
        assert _is_allowed_mime(None) is True


# ═══════════════════════════════════════════════════════════════════════════════
# 4. _classify_status
# ═══════════════════════════════════════════════════════════════════════════════


class TestClassifyStatus:
    @pytest.mark.parametrize("code", [200, 201, 206, 299])
    def test_2xx_is_ok(self, code: int) -> None:
        assert _classify_status(code) == "ok"

    @pytest.mark.parametrize("code", list(FATAL_STATUS_CODES))
    def test_fatal_codes(self, code: int) -> None:
        assert _classify_status(code) == "fatal"

    @pytest.mark.parametrize("code", list(TRANSIENT_STATUS_CODES))
    def test_transient_codes(self, code: int) -> None:
        assert _classify_status(code) == "retry"

    def test_unknown_4xx_is_fatal(self) -> None:
        assert _classify_status(499) == "fatal"

    def test_unknown_5xx_is_fatal(self) -> None:
        # 599 is not in TRANSIENT_STATUS_CODES
        assert _classify_status(599) == "fatal"


# ═══════════════════════════════════════════════════════════════════════════════
# 5. _classify_exception
# ═══════════════════════════════════════════════════════════════════════════════


class TestClassifyException:
    def test_connection_error_retry(self) -> None:
        assert _classify_exception(requests.exceptions.ConnectionError()) == "retry"

    def test_timeout_retry(self) -> None:
        assert _classify_exception(requests.exceptions.Timeout()) == "retry"

    def test_chunked_encoding_retry(self) -> None:
        assert _classify_exception(requests.exceptions.ChunkedEncodingError()) == "retry"

    def test_ssl_error_fatal(self) -> None:
        assert _classify_exception(requests.exceptions.SSLError()) == "fatal"

    def test_too_many_redirects_fatal(self) -> None:
        assert _classify_exception(requests.exceptions.TooManyRedirects()) == "fatal"

    def test_invalid_url_fatal(self) -> None:
        assert _classify_exception(requests.exceptions.InvalidURL()) == "fatal"

    def test_missing_schema_fatal(self) -> None:
        assert _classify_exception(requests.exceptions.MissingSchema()) == "fatal"

    def test_invalid_schema_fatal(self) -> None:
        assert _classify_exception(requests.exceptions.InvalidSchema()) == "fatal"


# ═══════════════════════════════════════════════════════════════════════════════
# 6. _safe_filename
# ═══════════════════════════════════════════════════════════════════════════════


class TestSafeFilename:
    def test_normal_pdf_url(self) -> None:
        name = _safe_filename("https://example.com/loan-agreement.pdf")
        assert name.endswith(".pdf")
        assert "loan-agreement" in name

    def test_url_with_no_path_gets_extension(self) -> None:
        name = _safe_filename("https://example.com/", "application/pdf")
        # no path segment → falls back to "document.pdf" stem
        assert name.endswith(".pdf")

    def test_sanitises_special_chars(self) -> None:
        name = _safe_filename("https://example.com/file name & type!.pdf")
        assert " " not in name
        assert "&" not in name

    def test_adds_pdf_ext_for_pdf_content_type(self) -> None:
        name = _safe_filename("https://example.com/download?id=42", "application/pdf")
        assert name.endswith(".pdf")

    def test_sha1_suffix_makes_names_unique(self) -> None:
        n1 = _safe_filename("https://a.com/doc.pdf")
        n2 = _safe_filename("https://b.com/doc.pdf")
        assert n1 != n2

    def test_length_bounded(self) -> None:
        long_url = "https://example.com/" + "x" * 300 + ".pdf"
        assert len(_safe_filename(long_url)) < 180


# ═══════════════════════════════════════════════════════════════════════════════
# 7. download_file — integration (session mocked)
# ═══════════════════════════════════════════════════════════════════════════════


class TestDownloadFile:
    # ── success path ───────────────────────────────────────────────────────────

    def test_success_returns_download_result(self, tmp_path: Path) -> None:
        body = b"%PDF-1.4 test"
        with patch.object(dl._session, "get", return_value=_mock_response(body=body)):
            result = download_file("https://example.com/doc.pdf")
        assert isinstance(result, DownloadResult)
        assert result.status_code == 200
        assert result.content_type == "application/pdf"
        assert result.path.exists()
        assert result.path.read_bytes() == body
        assert result.file_size == len(body)

    def test_result_url_is_normalised(self, tmp_path: Path) -> None:
        resp = _mock_response(url="https://EXAMPLE.COM/doc.pdf?UTM_SOURCE=x")
        with patch.object(dl._session, "get", return_value=resp):
            result = download_file("https://example.com/doc.pdf")
        assert result is not None
        assert result.url == result.url.lower()

    # ── fatal HTTP status — no retry ───────────────────────────────────────────

    def test_404_returns_none_immediately(self) -> None:
        mock_get = MagicMock(return_value=_mock_response(status=404))
        with patch.object(dl._session, "get", mock_get):
            result = download_file("https://example.com/missing.pdf", retries=3)
        assert result is None
        assert mock_get.call_count == 1  # no retry on 404

    def test_403_returns_none_immediately(self) -> None:
        mock_get = MagicMock(return_value=_mock_response(status=403))
        with patch.object(dl._session, "get", mock_get):
            result = download_file("https://example.com/private.pdf", retries=3)
        assert result is None
        assert mock_get.call_count == 1

    # ── transient HTTP status — retried ────────────────────────────────────────

    def test_503_retries_up_to_limit(self) -> None:
        mock_get = MagicMock(return_value=_mock_response(status=503))
        with patch("time.sleep"), patch.object(dl._session, "get", mock_get):
            result = download_file("https://example.com/doc.pdf", retries=3)
        assert result is None
        assert mock_get.call_count == 3

    def test_503_then_200_succeeds(self) -> None:
        responses = [_mock_response(status=503), _mock_response(status=200)]
        mock_get = MagicMock(side_effect=responses)
        with patch("time.sleep"), patch.object(dl._session, "get", mock_get):
            result = download_file("https://example.com/doc.pdf", retries=3)
        assert result is not None
        assert result.status_code == 200
        assert mock_get.call_count == 2

    def test_429_honours_retry_after_header(self) -> None:
        resp = _mock_response(status=429, retry_after="5")
        mock_get = MagicMock(side_effect=[resp, _mock_response()])
        sleep_calls: list[float] = []
        with patch("time.sleep", side_effect=lambda s: sleep_calls.append(s)):
            with patch.object(dl._session, "get", mock_get):
                download_file("https://example.com/doc.pdf", retries=2)
        # Retry-After=5 should dominate backoff (which is 1 s on attempt 0).
        assert sleep_calls[0] >= 5.0

    # ── network exceptions ──────────────────────────────────────────────────────

    def test_connection_error_retries(self) -> None:
        mock_get = MagicMock(
            side_effect=requests.exceptions.ConnectionError("refused")
        )
        with patch("time.sleep"), patch.object(dl._session, "get", mock_get):
            result = download_file("https://example.com/doc.pdf", retries=3)
        assert result is None
        assert mock_get.call_count == 3

    def test_connection_error_then_success(self) -> None:
        mock_get = MagicMock(
            side_effect=[
                requests.exceptions.ConnectionError("refused"),
                _mock_response(),
            ]
        )
        with patch("time.sleep"), patch.object(dl._session, "get", mock_get):
            result = download_file("https://example.com/doc.pdf", retries=3)
        assert result is not None

    def test_ssl_error_fatal_no_retry(self) -> None:
        mock_get = MagicMock(
            side_effect=requests.exceptions.SSLError("cert verify failed")
        )
        with patch.object(dl._session, "get", mock_get):
            result = download_file("https://example.com/doc.pdf", retries=3)
        assert result is None
        assert mock_get.call_count == 1

    def test_too_many_redirects_fatal_no_retry(self) -> None:
        mock_get = MagicMock(
            side_effect=requests.exceptions.TooManyRedirects()
        )
        with patch.object(dl._session, "get", mock_get):
            result = download_file("https://example.com/doc.pdf", retries=3)
        assert result is None
        assert mock_get.call_count == 1

    # ── SSRF protection ────────────────────────────────────────────────────────

    def test_ssrf_private_ip_blocked(self) -> None:
        with patch("socket.getaddrinfo", return_value=_addr_info("10.0.0.1")):
            result = download_file("https://internal.corp/secret.pdf")
        assert result is None

    def test_ssrf_localhost_blocked(self) -> None:
        with patch("socket.getaddrinfo", return_value=_addr_info("127.0.0.1")):
            result = download_file("http://localhost/admin")
        assert result is None

    def test_ssrf_public_ip_passes_through(self) -> None:
        with (
            patch("socket.getaddrinfo", return_value=_addr_info("93.184.216.34")),
            patch.object(dl._session, "get", return_value=_mock_response()),
        ):
            result = download_file("https://example.com/doc.pdf")
        assert result is not None

    # ── URL validation ─────────────────────────────────────────────────────────

    def test_invalid_scheme_returns_none(self) -> None:
        result = download_file("ftp://example.com/file.pdf")
        assert result is None

    def test_empty_url_returns_none(self) -> None:
        result = download_file("")
        assert result is None

    # ── MIME validation ────────────────────────────────────────────────────────

    def test_image_mime_rejected(self) -> None:
        resp = _mock_response(content_type="image/jpeg")
        with patch.object(dl._session, "get", return_value=resp):
            result = download_file("https://example.com/photo.jpg")
        assert result is None

    def test_missing_content_type_accepted(self) -> None:
        resp = _mock_response(content_type=None)
        with patch.object(dl._session, "get", return_value=resp):
            result = download_file("https://example.com/doc")
        assert result is not None

    # ── cancellation ───────────────────────────────────────────────────────────

    def test_cancel_before_attempt(self) -> None:
        ev = threading.Event()
        ev.set()
        mock_get = MagicMock()
        with patch.object(dl._session, "get", mock_get):
            result = download_file(
                "https://example.com/doc.pdf",
                cancel_event=ev,
            )
        assert result is None
        mock_get.assert_not_called()

    def test_cancel_mid_stream(self) -> None:
        ev = threading.Event()
        chunks = [b"chunk1", b"chunk2", b"chunk3"]
        resp = _mock_response()
        # Set the event after the first chunk is yielded.
        call_count = [0]

        def _iter_content(chunk_size):
            for chunk in chunks:
                if call_count[0] >= 1:
                    ev.set()
                call_count[0] += 1
                yield chunk

        resp.iter_content = _iter_content
        with patch.object(dl._session, "get", return_value=resp):
            result = download_file(
                "https://example.com/doc.pdf",
                cancel_event=ev,
            )
        assert result is None

    # ── size cap ───────────────────────────────────────────────────────────────

    def test_response_exceeding_size_cap_returns_none(self, monkeypatch) -> None:
        monkeypatch.setattr(dl, "MAX_RESPONSE_BYTES", 10)
        body = b"X" * 20  # exceeds 10-byte cap
        resp = _mock_response(body=body)
        with patch.object(dl._session, "get", return_value=resp):
            result = download_file("https://example.com/huge.pdf")
        assert result is None

    # ── User-Agent rotation ────────────────────────────────────────────────────

    def test_user_agent_from_pool_used(self) -> None:
        custom_agents = ["AgentA/1.0", "AgentB/1.0"]
        seen_agents: list[str] = []

        def _capture_get(url, **kwargs):
            seen_agents.append(kwargs["headers"]["User-Agent"])
            return _mock_response()

        with patch.object(dl._session, "get", side_effect=_capture_get):
            for _ in range(10):
                download_file(
                    "https://example.com/doc.pdf",
                    user_agents=custom_agents,
                )
        # Both agents must appear at least once in 10 calls (probability ~1-(0.5^10)).
        assert "AgentA/1.0" in seen_agents
        assert "AgentB/1.0" in seen_agents

    def test_default_user_agents_used_when_none_supplied(self) -> None:
        seen: list[str] = []

        def _capture(url, **kwargs):
            seen.append(kwargs["headers"]["User-Agent"])
            return _mock_response()

        with patch.object(dl._session, "get", side_effect=_capture):
            download_file("https://example.com/doc.pdf")
        assert seen[0] in dl.USER_AGENTS

    # ── exponential back-off ───────────────────────────────────────────────────

    def test_backoff_increases_with_each_attempt(self) -> None:
        mock_get = MagicMock(return_value=_mock_response(status=503))
        delays: list[float] = []
        with (
            patch("time.sleep", side_effect=lambda s: delays.append(s)),
            patch.object(dl._session, "get", mock_get),
        ):
            download_file("https://example.com/doc.pdf", retries=4)
        # Each successive delay should be >= the previous one.
        for i in range(len(delays) - 1):
            assert delays[i + 1] >= delays[i]

    # ── timeout normalisation ──────────────────────────────────────────────────

    def test_int_timeout_becomes_tuple(self) -> None:
        received: list = []

        def _capture(url, **kwargs):
            received.append(kwargs["timeout"])
            return _mock_response()

        with patch.object(dl._session, "get", side_effect=_capture):
            download_file("https://example.com/doc.pdf", timeout=45)
        assert isinstance(received[0], tuple)
        connect, read = received[0]
        assert connect <= 10
        assert read == 45

    def test_tuple_timeout_passed_directly(self) -> None:
        received: list = []

        def _capture(url, **kwargs):
            received.append(kwargs["timeout"])
            return _mock_response()

        with patch.object(dl._session, "get", side_effect=_capture):
            download_file("https://example.com/doc.pdf", timeout=(5, 120))
        assert received[0] == (5, 120)

    # ── robots.txt hook ────────────────────────────────────────────────────────

    def test_check_robots_false_skips_robots(self) -> None:
        """Default check_robots=False must never consult robots_cache."""
        with (
            patch.object(robots_cache, "can_fetch", return_value=False) as mock_cf,
            patch.object(dl._session, "get", return_value=_mock_response()),
        ):
            result = download_file(
                "https://example.com/doc.pdf",
                check_robots=False,
            )
        mock_cf.assert_not_called()
        assert result is not None

    def test_check_robots_true_blocks_disallowed_url(self) -> None:
        with patch.object(robots_cache, "can_fetch", return_value=False):
            result = download_file(
                "https://example.com/doc.pdf",
                check_robots=True,
            )
        assert result is None

    def test_check_robots_true_allows_allowed_url(self) -> None:
        with (
            patch.object(robots_cache, "can_fetch", return_value=True),
            patch.object(dl._session, "get", return_value=_mock_response()),
        ):
            result = download_file(
                "https://example.com/doc.pdf",
                check_robots=True,
            )
        assert result is not None


# ═══════════════════════════════════════════════════════════════════════════════
# 8. RobotsCache
# ═══════════════════════════════════════════════════════════════════════════════


class TestRobotsCache:
    def _make_cache(self, ttl: float = 3600.0) -> RobotsCache:
        return RobotsCache(ttl=ttl, fetch_timeout=2.0)

    def test_can_fetch_when_robots_allows(self) -> None:
        robots_txt = "User-agent: *\nAllow: /"
        resp = MagicMock(status_code=200, text=robots_txt)
        with patch("requests.get", return_value=resp):
            cache = self._make_cache()
            assert cache.can_fetch("https://example.com/doc.pdf") is True

    def test_can_fetch_when_robots_disallows(self) -> None:
        robots_txt = "User-agent: *\nDisallow: /"
        resp = MagicMock(status_code=200, text=robots_txt)
        with patch("requests.get", return_value=resp):
            cache = self._make_cache()
            assert cache.can_fetch("https://example.com/doc.pdf") is False

    def test_fetch_error_defaults_to_allow(self) -> None:
        with patch("requests.get", side_effect=Exception("network error")):
            cache = self._make_cache()
            assert cache.can_fetch("https://example.com/doc.pdf") is True

    def test_result_cached_within_ttl(self) -> None:
        robots_txt = "User-agent: *\nAllow: /"
        resp = MagicMock(status_code=200, text=robots_txt)
        with patch("requests.get", return_value=resp) as mock_get:
            cache = self._make_cache()
            cache.can_fetch("https://example.com/doc.pdf")
            cache.can_fetch("https://example.com/other.pdf")
        # Second call must hit the cache, not the network.
        assert mock_get.call_count == 1

    def test_cache_expires_after_ttl(self) -> None:
        robots_txt = "User-agent: *\nAllow: /"
        resp = MagicMock(status_code=200, text=robots_txt)
        with patch("requests.get", return_value=resp) as mock_get:
            cache = RobotsCache(ttl=0.01, fetch_timeout=1.0)  # 10 ms TTL
            cache.can_fetch("https://example.com/a.pdf")
            time.sleep(0.05)                                   # let it expire
            cache.can_fetch("https://example.com/b.pdf")
        assert mock_get.call_count == 2

    def test_thread_safety(self) -> None:
        """Multiple threads hitting the same domain must not double-fetch."""
        robots_txt = "User-agent: *\nAllow: /"
        resp = MagicMock(status_code=200, text=robots_txt)
        call_count: list[int] = [0]

        def _slow_get(*args, **kwargs):
            time.sleep(0.02)  # simulate slow network
            call_count[0] += 1
            return resp

        cache = self._make_cache()
        threads = [
            threading.Thread(
                target=cache.can_fetch, args=("https://example.com/doc.pdf",)
            )
            for _ in range(8)
        ]
        with patch("requests.get", side_effect=_slow_get):
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        # Some threads may race before the cache is populated, but the count
        # should be far less than 8 (ideally 1 or 2).
        assert call_count[0] <= 4

    def test_non_200_robots_allows_all(self) -> None:
        resp = MagicMock(status_code=404, text="")
        with patch("requests.get", return_value=resp):
            cache = self._make_cache()
            # 404 on robots.txt → empty parser → allow everything
            assert cache.can_fetch("https://example.com/doc.pdf") is True


# ═══════════════════════════════════════════════════════════════════════════════
# 9. download_pdf — backward-compat wrapper
# ═══════════════════════════════════════════════════════════════════════════════


class TestDownloadPdf:
    def test_returns_path_on_success(self) -> None:
        with patch.object(dl._session, "get", return_value=_mock_response()):
            path = download_pdf("https://example.com/doc.pdf")
        assert isinstance(path, Path)
        assert path.exists()

    def test_returns_none_on_failure(self) -> None:
        with patch.object(dl._session, "get", return_value=_mock_response(status=404)):
            path = download_pdf("https://example.com/missing.pdf")
        assert path is None

    def test_int_timeout_forwarded(self) -> None:
        received: list = []

        def _cap(url, **kwargs):
            received.append(kwargs["timeout"])
            return _mock_response()

        with patch.object(dl._session, "get", side_effect=_cap):
            download_pdf("https://example.com/doc.pdf", timeout=30)
        connect, read = received[0]
        assert read == 30


# ═══════════════════════════════════════════════════════════════════════════════
# 10. Session configuration
# ═══════════════════════════════════════════════════════════════════════════════


class TestSessionConfiguration:
    def test_max_redirects_set(self) -> None:
        assert dl._session.max_redirects == dl.MAX_REDIRECTS

    def test_http_adapter_mounted(self) -> None:
        from requests.adapters import HTTPAdapter
        adapter = dl._session.get_adapter("https://example.com")
        assert isinstance(adapter, HTTPAdapter)
