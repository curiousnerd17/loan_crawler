"""The OCR Intelligence Engine orchestrator.

Ties the collaborators together behind constructor injection (requirement 15) and
produces the structured :class:`OcrDocument` (requirement 12). Key behaviours:

* Digital pages use the embedded text layer; **OCR runs only on scanned pages**
  (requirements 1, 13).
* Each page is processed independently and defensively — one bad page yields an
  ``ERROR`` page, never a crash (requirement 14). Page independence also makes
  future parallelisation a drop-in (see README).
* Repeated headers/footers are confirmed across pages and kept separate from body
  text (requirement 7); signature regions are excluded from OCR text
  (requirement 9); tables are kept structured and their text suppressed from the
  body flow (requirement 6).
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from crawler.language_detection import detect_language

from .engines import default_ocr_engine
from .errors import CorruptedPdfError, EncryptedPdfError
from .interfaces import (
    ImageDetector,
    LayoutAnalyzer,
    OcrEngine,
    PageContext,
    SignatureDetector,
    StampDetector,
    TableExtractor,
)
from .layout import DefaultLayoutAnalyzer
from .models import (
    BlockRole,
    OcrDocument,
    OcrPage,
    OcrWord,
    PageKind,
    PdfKind,
    Signature,
    Table,
    TextBlock,
)
from .pdf_analyzer import PdfAnalyzer
from .reading_order import ReadingOrderResolver
from .regions import HeuristicSignatureDetector, OpenCvStampDetector, PyMuPdfImageDetector
from .tables import default_table_extractor

logger = logging.getLogger(__name__)


class OcrIntelligenceEngine:
    """Loan-document OCR engine. All collaborators are injectable (requirement 15)."""

    def __init__(
        self,
        *,
        ocr_engine: Optional[OcrEngine] = None,
        pdf_analyzer: Optional[PdfAnalyzer] = None,
        layout_analyzer: Optional[LayoutAnalyzer] = None,
        table_extractor: Optional[TableExtractor] = None,
        image_detector: Optional[ImageDetector] = None,
        stamp_detector: Optional[StampDetector] = None,
        signature_detector: Optional[SignatureDetector] = None,
        reading_order: Optional[ReadingOrderResolver] = None,
        detect_regions: bool = True,
        detect_regions_on_digital: bool = False,
        ocr_stamps: bool = True,
        ocr_images: bool = False,
        languages: tuple[str, ...] = ("en", "hi"),
    ) -> None:
        self.ocr_engine = ocr_engine or default_ocr_engine()
        self.pdf_analyzer = pdf_analyzer or PdfAnalyzer()
        self.layout_analyzer = layout_analyzer or DefaultLayoutAnalyzer()
        self.table_extractor = table_extractor or default_table_extractor()
        self.image_detector = image_detector or PyMuPdfImageDetector()
        self.stamp_detector = stamp_detector or OpenCvStampDetector()
        self.signature_detector = signature_detector or HeuristicSignatureDetector()
        self.reading_order = reading_order or ReadingOrderResolver()
        self.detect_regions = detect_regions
        # Render a raster for digital pages only when explicitly asked: stamps and
        # signatures on digital PDFs are embedded images (caught by the image
        # detector, which needs no raster), so we avoid rendering every digital
        # page just to look for them (audit H2).
        self.detect_regions_on_digital = detect_regions_on_digital
        self.ocr_stamps = ocr_stamps
        self.ocr_images = ocr_images
        self.languages = languages

    # -- public entry point -------------------------------------------------- #

    def extract_document(self, path: str | Path) -> OcrDocument:
        """Analyse *path* and return a structured :class:`OcrDocument`.

        Never raises for a bad input — returns a degraded document with a
        descriptive ``status`` instead (requirement 14).
        """
        try:
            doc = self.pdf_analyzer.open(path)
        except EncryptedPdfError:
            return OcrDocument("encrypted", PdfKind.ENCRYPTED, 0, metadata={"source": str(path)})
        except CorruptedPdfError:
            return OcrDocument("corrupted", PdfKind.CORRUPTED, 0, metadata={"source": str(path)})
        except Exception as exc:  # ultimate safety net
            logger.warning("OCR open failed for %s: %s", path, exc)
            return OcrDocument("error", PdfKind.CORRUPTED, 0, metadata={"source": str(path), "error": str(exc)})

        try:
            return self._process_document(doc, path)
        except Exception as exc:  # ultimate safety net — never crash the crawler (M4)
            logger.warning("OCR processing failed for %s: %s", path, exc)
            return OcrDocument("error", PdfKind.CORRUPTED, 0, metadata={"source": str(path), "error": str(exc)})
        finally:
            try:
                doc.close()
            except Exception:
                pass

    # -- document ------------------------------------------------------------ #

    def _process_document(self, doc, path: str | Path) -> OcrDocument:
        pdf_kind, page_kinds = self.pdf_analyzer.classify_document(doc)
        pages: list[OcrPage] = []
        page_count = int(getattr(doc, "page_count", len(page_kinds)) or 0)
        for index in range(page_count):
            number = index + 1
            kind = page_kinds[index] if index < len(page_kinds) else PageKind.ERROR
            # Guard both page load and processing: a single damaged page must never
            # sink the document or crash the crawler (M4).
            try:
                page = doc.load_page(index)
                pages.append(self._process_page(page, number, kind))
            except Exception as exc:
                logger.warning("OCR page %s failed: %s", number, exc)
                pages.append(OcrPage(page_number=number, kind=PageKind.ERROR, width=0.0, height=0.0))

        self._confirm_repeated_headers_footers(pages)

        body = "\n".join(p.body_text for p in pages)
        language = detect_language(body) if body.strip() else "en"
        page_confs = [p.confidence for p in pages if p.text_blocks]
        confidence = sum(page_confs) / len(page_confs) if page_confs else 0.0
        status = "empty" if pdf_kind == PdfKind.EMPTY else "ok"

        return OcrDocument(
            status=status,
            pdf_kind=pdf_kind,
            page_count=len(pages),
            language=language,
            confidence=confidence,
            pages=pages,
            metadata={
                "source": str(path),
                "ocr_engine": self.ocr_engine.name,
                "page_kinds": [k.value for k in page_kinds],
            },
        )

    # -- page ---------------------------------------------------------------- #

    def _process_page(self, page, number: int, kind: PageKind) -> OcrPage:
        # Render a raster only when it is actually needed: always for scanned pages
        # (OCR), and for digital pages only when region detection on digital is
        # explicitly enabled. Pure-text digital pages never render (audit H2).
        need_raster = kind == PageKind.SCANNED or (self.detect_regions and self.detect_regions_on_digital)

        if kind == PageKind.DIGITAL:
            words = self.pdf_analyzer.digital_words(page)
            context = self.pdf_analyzer.build_context(page, number, words=words, render=need_raster)
        elif kind == PageKind.SCANNED:
            context = self.pdf_analyzer.build_context(page, number, words=[], render=True)
            context.words = self._ocr_page(context)
        else:  # BLANK / ERROR → still emit a well-formed page
            context = self.pdf_analyzer.build_context(page, number, words=[], render=need_raster)

        layout = self.layout_analyzer.analyze(context)
        blocks = layout.blocks

        tables = self._safe(lambda: self.table_extractor.extract(context), [])
        blocks = self._suppress_table_text(blocks, tables)

        images, stamps, signatures = [], [], []
        if self.detect_regions:
            # Image detection needs no raster (uses embedded-image descriptors); the
            # OpenCV stamp/signature detectors no-op when no raster was rendered.
            images = self._safe(lambda: self.image_detector.detect(context), [])
            stamps = self._safe(lambda: self.stamp_detector.detect(context), [])
            signatures = self._safe(lambda: self.signature_detector.detect(context), [])
            blocks = self._suppress_signature_text(blocks, signatures)
            if stamps and self.ocr_stamps and context.raster is not None:
                self._ocr_stamp_text(context, stamps)  # preserve stamp text separately (M2)

        ordered = self._resolve_reading_order(blocks, tables, layout.columns, context)
        language = detect_language("\n".join(b.text for b in ordered if b.role == BlockRole.BODY)) if ordered else "en"
        confidence = (sum(b.confidence for b in ordered) / len(ordered)) if ordered else 0.0

        return OcrPage(
            page_number=number,
            kind=kind,
            width=context.width,
            height=context.height,
            rotation=context.rotation,
            language=language,
            confidence=confidence,
            text_blocks=ordered,
            tables=tables,
            stamps=stamps,
            signatures=signatures,
            images=images,
            columns=layout.columns,
        )

    def _resolve_reading_order(self, blocks, tables, columns, context) -> list[TextBlock]:
        """Resolve reading order with tables positioned in the flow (M3).

        Each table contributes a placeholder block so the resolver assigns it a
        position among the text; the position is copied back onto the table and the
        placeholders are dropped from the returned text blocks.
        """
        placeholders: list[TextBlock] = []
        for table in tables:
            ph = TextBlock(
                text="",
                confidence=table.confidence,
                bbox=table.bbox,
                page_number=table.page_number,
                ocr_engine="table",
                role=BlockRole.TABLE,
            )
            ph.column = self._column_for(table.bbox.cx, columns)
            placeholders.append(ph)

        ordered_all = self.reading_order.resolve(
            blocks + placeholders,
            page_width=context.width,
            page_height=context.height,
            columns=columns,
        )
        for ph, table in zip(placeholders, tables):
            table.reading_order = ph.reading_order
        return [b for b in ordered_all if b.role != BlockRole.TABLE]

    def _ocr_stamp_text(self, context: PageContext, stamps) -> None:
        """OCR each detected stamp's region and store the text on the stamp (M2)."""
        raster = context.raster
        scale = context.raster_scale or 1.0
        height, width = raster.shape[:2]
        for stamp in stamps:
            x0 = max(0, int(stamp.bbox.x0 * scale))
            y0 = max(0, int(stamp.bbox.y0 * scale))
            x1 = min(width, int(stamp.bbox.x1 * scale))
            y1 = min(height, int(stamp.bbox.y1 * scale))
            if x1 - x0 < 4 or y1 - y0 < 4:
                continue
            try:
                words = self.ocr_engine.recognize(raster[y0:y1, x0:x1], languages=self.languages)
                stamp.text = " ".join(w.text for w in words).strip()
            except Exception:
                continue

    @staticmethod
    def _column_for(cx: float, columns) -> int:
        """Left-to-right column rank whose x-range contains *cx* (nearest otherwise)."""
        if len(columns) <= 1:
            return 0
        order = sorted(range(len(columns)), key=lambda i: columns[i].x0)
        rank = {col_idx: pos for pos, col_idx in enumerate(order)}
        best, best_dist = 0, float("inf")
        for i, col in enumerate(columns):
            if col.x0 - 1 <= cx <= col.x1 + 1:
                return rank[i]
            dist = min(abs(cx - col.x0), abs(cx - col.x1))
            if dist < best_dist:
                best, best_dist = i, dist
        return rank[best]

    def _ocr_page(self, context: PageContext) -> list[OcrWord]:
        if context.raster is None:
            return []
        try:
            pixel_words = self.ocr_engine.recognize(context.raster, languages=self.languages)
        except Exception as exc:
            logger.info("OCR backend %s unavailable/failed: %s", self.ocr_engine.name, exc)
            return []
        scale = context.raster_scale or 1.0
        return [
            OcrWord(text=w.text, confidence=w.confidence, bbox=w.bbox.scaled(1.0 / scale), engine=w.engine)
            for w in pixel_words
        ]

    # -- post-processing ----------------------------------------------------- #

    @staticmethod
    def _suppress_table_text(blocks: list[TextBlock], tables: list[Table]) -> list[TextBlock]:
        if not tables:
            return blocks
        kept: list[TextBlock] = []
        for b in blocks:
            inside = any(
                t.bbox.x0 - 1 <= b.bbox.cx <= t.bbox.x1 + 1 and t.bbox.y0 - 1 <= b.bbox.cy <= t.bbox.y1 + 1
                for t in tables
            )
            if not inside:
                kept.append(b)
        return kept

    @staticmethod
    def _suppress_signature_text(blocks: list[TextBlock], signatures: list[Signature]) -> list[TextBlock]:
        if not signatures:
            return blocks
        kept: list[TextBlock] = []
        for b in blocks:
            inside = any(
                s.bbox.x0 - 1 <= b.bbox.cx <= s.bbox.x1 + 1 and s.bbox.y0 - 1 <= b.bbox.cy <= s.bbox.y1 + 1
                for s in signatures
            )
            if not inside:
                kept.append(b)
        return kept

    def _confirm_repeated_headers_footers(self, pages: list[OcrPage]) -> None:
        """Keep header/footer roles only for text that *repeats* across pages (req 7)."""
        n = len(pages)
        if n < 2:
            return
        threshold = max(2, math.ceil(0.5 * n))
        counts: dict[str, int] = {}
        for page in pages:
            seen_on_page: set[str] = set()
            for b in page.text_blocks:
                if b.role in (BlockRole.HEADER, BlockRole.FOOTER):
                    key = self._normalize(b.text)
                    if key and key not in seen_on_page:
                        counts[key] = counts.get(key, 0) + 1
                        seen_on_page.add(key)
        for page in pages:
            for b in page.text_blocks:
                if b.role in (BlockRole.HEADER, BlockRole.FOOTER):
                    if counts.get(self._normalize(b.text), 0) < threshold:
                        b.role = BlockRole.BODY  # not actually repeated → real content

    @staticmethod
    def _normalize(text: str) -> str:
        text = re.sub(r"\d+", "#", text.lower())
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default


# --------------------------------------------------------------------------- #
# Process-wide default engine + convenience function
# --------------------------------------------------------------------------- #

_DEFAULT_ENGINE: Optional[OcrIntelligenceEngine] = None


def get_default_engine() -> OcrIntelligenceEngine:
    """Return a cached default engine (auto-selects the best OCR backend)."""
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        _DEFAULT_ENGINE = OcrIntelligenceEngine()
    return _DEFAULT_ENGINE


def extract_document(path: str | Path) -> OcrDocument:
    """Convenience: analyse *path* with the process-wide default engine."""
    return get_default_engine().extract_document(path)
