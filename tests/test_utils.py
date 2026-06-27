from crawler.utils import is_calendar_trap, normalize_url


def test_normalize_url_removes_tracking_and_fragment():
    url = "HTTPS://Example.COM/a/../loan.pdf?utm_source=x&b=2&a=1#section"
    assert normalize_url(url) == "https://example.com/loan.pdf?a=1&b=2"


def test_calendar_trap_detection():
    assert is_calendar_trap("https://example.com/news/2026/06/07/")
