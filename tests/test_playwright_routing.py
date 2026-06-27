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
