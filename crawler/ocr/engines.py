"""Concrete OCR backends and the backend registry (requirement 3).

Tesseract is the shipped backend. EasyOCR and PaddleOCR are provided as *plugin
adapters* that conform to the same :class:`OcrEngine` interface but report
themselves unavailable until their (heavy) libraries are installed — demonstrating
that a new backend plugs in without any change to the orchestrator or downstream
code. :class:`NullOcrEngine` is the graceful-degradation backend used when no real
OCR is installed: scanned pages then yield empty text instead of crashing.

All third-party imports are lazy/guarded so importing this module never fails,
regardless of which OCR libraries are present in the environment.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from .errors import OcrEngineUnavailable
from .interfaces import NDArray, OcrEngine
from .models import BoundingBox, OcrWord

logger = logging.getLogger(__name__)

# ISO-639-1 → backend-specific language codes.
_TESS_LANG = {"en": "eng", "hi": "hin", "mr": "mar", "ne": "nep", "bn": "ben", "ta": "tam", "te": "tel"}


class NullOcrEngine(OcrEngine):
    """No-op backend. Always available; recognises nothing.

    Used so a document with scanned pages still produces a well-formed
    :class:`~crawler.ocr.models.OcrDocument` (empty text on those pages) when no
    real OCR backend is installed — the crawler must never crash (requirement 14).
    """

    name = "null"

    def recognize(self, image: NDArray, *, languages: tuple[str, ...] = ("en",)) -> list[OcrWord]:
        return []

    def is_available(self) -> bool:
        return True


class TesseractEngine(OcrEngine):
    """Tesseract backend via ``pytesseract`` (requirement 3, 5).

    Produces word-level boxes and per-word confidences. Boxes are in **pixel**
    coordinates of the supplied image; the orchestrator scales them to points.
    """

    name = "tesseract"

    def __init__(self, *, min_confidence: float = 0.30) -> None:
        self._min_confidence = min_confidence

    def is_available(self) -> bool:
        try:
            import pytesseract

            pytesseract.get_tesseract_version()
            return True
        except Exception:
            return False

    def recognize(self, image: NDArray, *, languages: tuple[str, ...] = ("en",)) -> list[OcrWord]:
        try:
            import pytesseract
            from PIL import Image
        except Exception as exc:  # library missing
            raise OcrEngineUnavailable("pytesseract/Pillow not installed") from exc

        lang = "+".join(dict.fromkeys(_TESS_LANG.get(code, "eng") for code in languages)) or "eng"
        pil = image if hasattr(image, "save") else Image.fromarray(image)
        try:
            data = pytesseract.image_to_data(pil, lang=lang, output_type=pytesseract.Output.DICT)
        except Exception as exc:  # native binary missing or failed
            raise OcrEngineUnavailable(f"tesseract run failed: {exc}") from exc

        words: list[OcrWord] = []
        n = len(data.get("text", []))
        for i in range(n):
            text = (data["text"][i] or "").strip()
            if not text:
                continue
            try:
                conf = float(data["conf"][i])
            except (TypeError, ValueError):
                conf = -1.0
            conf = conf / 100.0 if conf >= 0 else 0.0
            if conf < self._min_confidence:
                continue
            x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
            words.append(
                OcrWord(text=text, confidence=conf, bbox=BoundingBox(x, y, x + w, y + h), engine=self.name)
            )
        return words


class _LazyPluginEngine(OcrEngine):
    """Base for future plugin backends that are present only when their lib is."""

    name = "plugin"
    _module: str = ""

    def is_available(self) -> bool:
        try:
            __import__(self._module)
            return True
        except Exception:
            return False

    def recognize(self, image: NDArray, *, languages: tuple[str, ...] = ("en",)) -> list[OcrWord]:
        if not self.is_available():
            raise OcrEngineUnavailable(
                f"{self.name} backend requires the optional '{self._module}' package"
            )
        return self._recognize(image, languages)

    def _recognize(self, image: NDArray, languages: tuple[str, ...]) -> list[OcrWord]:  # pragma: no cover
        raise NotImplementedError


class EasyOcrEngine(_LazyPluginEngine):
    """EasyOCR plugin adapter (future backend)."""

    name = "easyocr"
    _module = "easyocr"

    def _recognize(self, image, languages):  # pragma: no cover - exercised only when installed
        import easyocr

        reader = easyocr.Reader([c for c in languages] or ["en"], gpu=False)
        words: list[OcrWord] = []
        for box, text, conf in reader.readtext(image):
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            words.append(
                OcrWord(
                    text=str(text).strip(),
                    confidence=float(conf),
                    bbox=BoundingBox(min(xs), min(ys), max(xs), max(ys)),
                    engine=self.name,
                )
            )
        return [w for w in words if w.text]


class PaddleOcrEngine(_LazyPluginEngine):
    """PaddleOCR plugin adapter (future backend)."""

    name = "paddleocr"
    _module = "paddleocr"

    def _recognize(self, image, languages):  # pragma: no cover - exercised only when installed
        from paddleocr import PaddleOCR

        ocr = PaddleOCR(use_angle_cls=False, lang=(languages[0] if languages else "en"), show_log=False)
        words: list[OcrWord] = []
        for line in ocr.ocr(image, cls=False) or []:
            for seg in line or []:
                if isinstance(seg, list) and len(seg) >= 2:
                    box, (text, conf) = seg[0], seg[1]
                    xs = [p[0] for p in box]
                    ys = [p[1] for p in box]
                    words.append(
                        OcrWord(
                            text=str(text).strip(),
                            confidence=float(conf),
                            bbox=BoundingBox(min(xs), min(ys), max(xs), max(ys)),
                            engine=self.name,
                        )
                    )
        return [w for w in words if w.text]


#: Registry of known backends. Future engines register here; the factory below
#: resolves a name to an instance without the caller importing the concrete class.
ENGINE_REGISTRY: dict[str, Callable[[], OcrEngine]] = {
    "null": NullOcrEngine,
    "tesseract": TesseractEngine,
    "easyocr": EasyOcrEngine,
    "paddleocr": PaddleOcrEngine,
}


def register_engine(name: str, factory: Callable[[], OcrEngine]) -> None:
    """Register a custom OCR backend factory under *name*."""
    ENGINE_REGISTRY[name.lower()] = factory


def get_engine(name: str) -> OcrEngine:
    """Instantiate a registered backend by name (raises if unknown)."""
    try:
        return ENGINE_REGISTRY[name.lower()]()
    except KeyError as exc:
        raise OcrEngineUnavailable(f"Unknown OCR engine {name!r}; known: {sorted(ENGINE_REGISTRY)}") from exc


def default_ocr_engine() -> OcrEngine:
    """Pick the best available backend: Tesseract if usable, else the null backend."""
    tess = TesseractEngine()
    if tess.is_available():
        return tess
    logger.info("OCR: Tesseract unavailable; scanned pages will yield no text (NullOcrEngine).")
    return NullOcrEngine()
