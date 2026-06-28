"""PDF + page analysis: decide what is digital vs scanned, and build PageContext.

Implements requirements 1 (digital/scanned/mixed detection so OCR runs only when
required), 13 (skip OCR for digital pages), and the open-time error handling of
requirement 14 (encrypted / corrupted PDFs).

Everything here is PyMuPDF-specific and deliberately isolated so the rest of the
engine works on the neutral :class:`PageContext`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF — a hard dependency, already used across the crawler.

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore[assignment]

from .errors import CorruptedPdfError, EncryptedPdfError
from .interfaces import PageContext
from .models import BoundingBox, OcrWord, PageKind, PdfKind

logger = logging.getLogger(__name__)


@dataclass
class PdfAnalyzer:
    """Classifies documents/pages and renders the primitives detectors need.

    Thresholds are constructor fields (dependency injection / tunability).
    """

    digital_min_chars: int = 12       # ≥ this many chars ⇒ usable text layer
    scan_coverage: float = 0.45       # image area / page area ⇒ looks scanned
    scanned_text_max: int = 200       # below this many chars under a big image ⇒ scan
    render_dpi: int = 200             # raster DPI for OCR / vision detectors

    # -- open ---------------------------------------------------------------- #

    def open(self, path: str | Path) -> "fitz.Document":
        """Open a PDF, raising typed errors for encrypted/corrupted files."""
        try:
            doc = fitz.open(str(path))
        except Exception as exc:  # FileDataError, RuntimeError, …
            raise CorruptedPdfError(f"could not open PDF: {exc}") from exc
        if getattr(doc, "needs_pass", False):
            # Try the common empty password; if still locked, it's encrypted.
            try:
                if not doc.authenticate(""):
                    raise EncryptedPdfError("PDF is password protected")
            except EncryptedPdfError:
                raise
            except Exception as exc:
                raise EncryptedPdfError(f"PDF is password protected: {exc}") from exc
        return doc

    # -- classification ------------------------------------------------------ #

    def _image_coverage(self, page: "fitz.Page") -> float:
        try:
            infos = page.get_image_info()
        except Exception:
            return 0.0
        page_area = max(1.0, page.rect.width * page.rect.height)
        covered = 0.0
        for info in infos:
            bbox = info.get("bbox")
            if bbox:
                covered += max(0.0, (bbox[2] - bbox[0])) * max(0.0, (bbox[3] - bbox[1]))
        return min(1.0, covered / page_area)

    def classify_page(self, page: "fitz.Page") -> PageKind:
        try:
            char_count = len((page.get_text("text") or "").strip())
        except Exception:
            return PageKind.ERROR
        coverage = self._image_coverage(page)
        # A near-full-page image carrying only a little text is a scan whose text
        # is just a watermark / header / thin prior-OCR layer — it must be OCR'd,
        # not skipped as "digital" (M5). Genuine digital pages either have no big
        # image, or have a big image *plus* substantial real text.
        if coverage >= self.scan_coverage and char_count < self.scanned_text_max:
            return PageKind.SCANNED
        if char_count >= self.digital_min_chars:
            return PageKind.DIGITAL
        # Some scanned pages report a single full-page image without a bbox match;
        # treat "has images, no text" as scanned too.
        try:
            if char_count == 0 and page.get_images():
                return PageKind.SCANNED
        except Exception:
            pass
        return PageKind.BLANK

    def classify_document(self, doc: "fitz.Document") -> tuple[PdfKind, list[PageKind]]:
        kinds: list[PageKind] = []
        for index in range(int(getattr(doc, "page_count", 0) or 0)):
            # Guard per-page load: a damaged page tree must not crash the crawl (M4).
            try:
                page = doc.load_page(index)
                kinds.append(self.classify_page(page))
            except Exception:
                kinds.append(PageKind.ERROR)
        non_blank = [k for k in kinds if k not in (PageKind.BLANK, PageKind.ERROR)]
        if not non_blank:
            return PdfKind.EMPTY, kinds
        has_digital = any(k == PageKind.DIGITAL for k in non_blank)
        has_scanned = any(k == PageKind.SCANNED for k in non_blank)
        if has_digital and has_scanned:
            return PdfKind.MIXED, kinds
        return (PdfKind.DIGITAL if has_digital else PdfKind.SCANNED), kinds

    # -- primitives ---------------------------------------------------------- #

    def digital_words(self, page: "fitz.Page") -> list[OcrWord]:
        """Words from the embedded text layer (confidence 1.0)."""
        words: list[OcrWord] = []
        try:
            for x0, y0, x1, y1, text, *_ in page.get_text("words"):
                text = (text or "").strip()
                if text:
                    words.append(
                        OcrWord(text=text, confidence=1.0, bbox=BoundingBox(x0, y0, x1, y1), engine="pymupdf")
                    )
        except Exception:
            return []
        return words

    def render_gray(self, page: "fitz.Page") -> tuple[Optional["np.ndarray"], float]:
        """Render the page to a grayscale numpy raster; return (raster, px_per_point)."""
        if np is None:
            return None, 1.0
        scale = self.render_dpi / 72.0
        try:
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, alpha=False)
            raster = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
            return raster, scale
        except Exception:
            return None, 1.0

    def build_context(
        self,
        page: "fitz.Page",
        page_number: int,
        *,
        words: Optional[list[OcrWord]] = None,
        render: bool = False,
    ) -> PageContext:
        """Assemble a :class:`PageContext` for *page*."""
        raster, scale = (self.render_gray(page) if render else (None, 1.0))
        try:
            drawings = page.get_drawings()
        except Exception:
            drawings = []
        try:
            image_infos = page.get_image_info()
        except Exception:
            image_infos = []
        return PageContext(
            page_number=page_number,
            width=page.rect.width,
            height=page.rect.height,
            rotation=int(getattr(page, "rotation", 0) or 0),
            words=words if words is not None else [],
            drawings=drawings,
            image_infos=image_infos,
            raster=raster,
            raster_scale=scale,
        )
