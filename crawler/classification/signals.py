"""Multi-signal input for the classification engine.

:class:`DocumentSignals` is the *only* input the engine accepts. It deliberately
carries raw, independent signals rather than a single blob of text so that the
classifier can weigh each source separately (requirement: *do not rely on only one
signal*) and report which source produced each piece of evidence.

The struct is intentionally decoupled from the rest of the platform: it has no
dependency on OCR, clause, financial or risk modules. Callers populate whichever
fields they have; missing signals are simply skipped during scoring.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse


def normalize_text(*parts: str | None) -> str:
    """Lower-case, fold separators to spaces, and collapse whitespace.

    Mirrors the normalization used by :mod:`crawler.document_detector` so the
    reused rule tables behave identically inside this engine.
    """
    text = " ".join(part or "" for part in parts)
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.lower().strip()


@dataclass(frozen=True)
class DocumentSignals:
    """Independent classification signals extracted from a discovered document.

    Every field is optional; the engine scores only the signals that are present.

    Attributes
    ----------
    text:
        Full extracted/OCR body text. The noisiest but most complete signal.
    url:
        Canonical URL the document was fetched from.
    filename:
        Stored file name (e.g. ``kfs-personal-loan.pdf``). Highly indicative.
    title:
        Document/page title or ``<title>`` text.
    headings:
        Section headings (``<h1>``..``<h3>``, bookmarks, bold lead-lines).
    metadata:
        Arbitrary key/value metadata (PDF info dict, HTTP headers, item fields).
    institution_type / institution_category:
        The *institution profile* signal — the registry's view of the issuer
        (e.g. ``bank``, ``nbfc``). Used as a strong prior for institution
        detection without overriding clear textual evidence.
    language:
        Detected language code, passed through for context (not scored).
    """

    text: str | None = None
    url: str | None = None
    filename: str | None = None
    title: str | None = None
    headings: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    institution_type: str | None = None
    institution_category: str | None = None
    language: str | None = None

    def effective_filename(self) -> str:
        """Return the filename, deriving it from the URL path when absent."""
        if self.filename:
            return self.filename
        if self.url:
            return Path(urlparse(self.url).path).name
        return ""

    def url_locator(self) -> str:
        """Return the URL path + query (the part worth pattern-matching)."""
        if not self.url:
            return ""
        parsed = urlparse(self.url)
        return f"{parsed.path} {parsed.query}".strip()

    def metadata_text(self) -> str:
        """Flatten metadata values into a single searchable string."""
        if not self.metadata:
            return ""
        return " ".join(str(v) for v in self.metadata.values() if v)

    @classmethod
    def from_item(
        cls,
        item: Mapping[str, Any] | None = None,
        *,
        text: str | None = None,
        url: str | None = None,
        filename: str | None = None,
        institution_type: str | None = None,
        institution_category: str | None = None,
        language: str | None = None,
    ) -> "DocumentSignals":
        """Build signals from a crawler item plus separately-extracted fields.

        Convenience for the pipeline: the item supplies url/title/headings while
        the extracted body text, stored filename and institution profile are
        passed explicitly.
        """
        item = item or {}
        return cls(
            text=text,
            url=url or item.get("url") or item.get("pdf"),
            filename=filename,
            title=item.get("title"),
            headings=tuple(item.get("headings") or ()),
            metadata={
                k: item[k]
                for k in ("source", "source_page_url", "anchor_text", "discovery_score")
                if item.get(k) is not None
            },
            institution_type=institution_type,
            institution_category=institution_category,
            language=language,
        )
