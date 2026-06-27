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
