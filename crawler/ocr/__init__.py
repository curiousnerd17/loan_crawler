"""OCR package.

This package keeps the **legacy** ``ocr_pdf`` text-extraction helper (used by the
frozen crawler pipeline via ``from crawler.ocr import ocr_pdf``) exactly as it was,
and additionally exposes the new structured **OCR Intelligence Engine**
(:class:`OcrIntelligenceEngine` / :func:`extract_document`).

The legacy implementation lives directly in this module — not a submodule — so the
module-level globals it relies on (``fitz``, ``PaddleOCR``, ``_PADDLE_AVAILABLE``,
``pytesseract``, ``_paddle_ocr_instance`` …) remain attributes of ``crawler.ocr``
and stay monkeypatchable by the existing tests. The legacy ``ocr_pdf`` returns a
flat string for backward compatibility; new code should prefer
:func:`extract_document`, which returns a structured :class:`OcrDocument`.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Optional
import threading

try:
    from paddleocr import PaddleOCR
    _PADDLE_AVAILABLE = True
except Exception:
    PaddleOCR = None
    _PADDLE_AVAILABLE = False

try:
    import pytesseract
    _TESSERACT_AVAILABLE = True
except Exception:
    pytesseract = None
    _TESSERACT_AVAILABLE = False

import fitz  # PyMuPDF

# Cached PaddleOCR instance and lock for thread-safe lazy init
_paddle_ocr_instance = None
_paddle_ocr_lock = threading.Lock()


def get_paddle_ocr():
    """Return a singleton PaddleOCR instance (lazy, thread-safe).

    Returns None if PaddleOCR is not available or instantiation fails.
    """
    global _paddle_ocr_instance
    if not _PADDLE_AVAILABLE:
        return None

    if _paddle_ocr_instance is None:
        with _paddle_ocr_lock:
            if _paddle_ocr_instance is None:
                try:
                    _paddle_ocr_instance = PaddleOCR(use_angle_cls=False, lang="en")
                except Exception:
                    _paddle_ocr_instance = None
    return _paddle_ocr_instance


def ocr_pdf(path: Path) -> Optional[str]:
    """OCR a PDF file. Prefer PaddleOCR (singleton) if available, fall back to Tesseract."""
    text_parts = []
    doc = fitz.open(str(path))
    try:
        ocr = get_paddle_ocr()
        if ocr is not None:
            from PIL import Image
            import numpy as np

            for page in doc:
                pix = page.get_pixmap(dpi=200)
                image = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
                try:
                    results = ocr.ocr(np.array(image), cls=False)
                    page_text = []
                    for line in results:
                        for seg in line:
                            if isinstance(seg, list) and len(seg) >= 2:
                                page_text.append(seg[1][0])
                    text_parts.append("\n".join(page_text))
                finally:
                    close_fn = getattr(image, "close", None)
                    if callable(close_fn):
                        try:
                            close_fn()
                        except Exception:
                            pass
            return "\n\n".join(text_parts)

        if _TESSERACT_AVAILABLE:
            from PIL import Image
            for page in doc:
                pix = page.get_pixmap(dpi=200)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                try:
                    page_text = pytesseract.image_to_string(img)
                    text_parts.append(page_text)
                finally:
                    close_fn = getattr(img, "close", None)
                    if callable(close_fn):
                        try:
                            close_fn()
                        except Exception:
                            pass
            return "\n\n".join(text_parts)

        return None
    finally:
        # Ensure the PyMuPDF document is closed if the object supports it.
        try:
            close_fn = getattr(doc, "close", None)
            if callable(close_fn):
                close_fn()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# New structured OCR Intelligence Engine (Phase 5) — additive public API.
# --------------------------------------------------------------------------- #

from .engine import OcrIntelligenceEngine, extract_document, get_default_engine
from .engines import (
    EasyOcrEngine,
    NullOcrEngine,
    PaddleOcrEngine,
    TesseractEngine,
    default_ocr_engine,
    get_engine,
    register_engine,
)
from .errors import CorruptedPdfError, EncryptedPdfError, OcrEngineUnavailable, OcrError
from .interfaces import (
    ImageDetector,
    LayoutAnalyzer,
    OcrEngine,
    PageContext,
    SignatureDetector,
    StampDetector,
    TableExtractor,
)
from .models import (
    BlockRole,
    BoundingBox,
    ImageRegion,
    OcrDocument,
    OcrPage,
    OcrWord,
    PageKind,
    PdfKind,
    Signature,
    Stamp,
    StampKind,
    Table,
    TableCell,
    TextBlock,
)
from .tables import (
    CompositeTableExtractor,
    OpenCvLineTableExtractor,
    VectorGridTableExtractor,
    default_table_extractor,
)

__all__ = [
    # legacy
    "ocr_pdf",
    "get_paddle_ocr",
    # engine
    "OcrIntelligenceEngine",
    "extract_document",
    "get_default_engine",
    # backends
    "OcrEngine",
    "TesseractEngine",
    "NullOcrEngine",
    "EasyOcrEngine",
    "PaddleOcrEngine",
    "default_ocr_engine",
    "get_engine",
    "register_engine",
    # interfaces
    "LayoutAnalyzer",
    "TableExtractor",
    "VectorGridTableExtractor",
    "OpenCvLineTableExtractor",
    "CompositeTableExtractor",
    "default_table_extractor",
    "StampDetector",
    "SignatureDetector",
    "ImageDetector",
    "PageContext",
    # models
    "OcrDocument",
    "OcrPage",
    "TextBlock",
    "OcrWord",
    "BoundingBox",
    "Table",
    "TableCell",
    "Stamp",
    "Signature",
    "ImageRegion",
    "PdfKind",
    "PageKind",
    "BlockRole",
    "StampKind",
    # errors
    "OcrError",
    "CorruptedPdfError",
    "EncryptedPdfError",
    "OcrEngineUnavailable",
]
