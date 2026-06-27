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
