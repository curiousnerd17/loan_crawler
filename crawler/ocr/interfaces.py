"""Abstract interfaces and the per-page context object.

These are the *extension points* of the engine (requirements 3 and 15). Each
collaborator — the OCR backend, layout analyser, table extractor and region
detectors — is an abstract base class. The orchestrator
(:class:`~crawler.ocr.engine.OcrIntelligenceEngine`) depends only on these
abstractions and receives concrete implementations by constructor injection, so a
new OCR backend (EasyOCR, PaddleOCR, a cloud API) or a smarter table detector can
be swapped in without touching any downstream code.

``PageContext`` carries the *already-extracted* primitives a detector needs (words,
vector drawings, embedded-image info, and optionally a rendered raster) rather than
a live PyMuPDF page. This keeps the detectors free of any PyMuPDF dependency and
makes them trivially unit-testable with hand-built contexts.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from .models import (
    BoundingBox,
    ImageRegion,
    OcrWord,
    Signature,
    Stamp,
    Table,
    TextBlock,
)

try:  # numpy is available, but keep the import soft so the module always loads.
    import numpy as _np

    NDArray = _np.ndarray
except Exception:  # pragma: no cover
    NDArray = Any  # type: ignore[misc,assignment]


@dataclass
class PageContext:
    """Pre-extracted primitives for one page, handed to every collaborator."""

    page_number: int
    width: float
    height: float
    rotation: int = 0
    #: Words in PDF-point space (from the text layer, or OCR scaled to points).
    words: list[OcrWord] = field(default_factory=list)
    #: Vector drawing primitives (PyMuPDF ``get_drawings`` dicts), points space.
    drawings: list[dict] = field(default_factory=list)
    #: Embedded-image descriptors (PyMuPDF ``get_image_info`` dicts).
    image_infos: list[dict] = field(default_factory=list)
    #: Optional rendered grayscale raster (numpy uint8 HxW) for vision detectors.
    raster: Optional[NDArray] = None
    #: Pixels-per-point of :attr:`raster` (for px→pt conversion of detections).
    raster_scale: float = 1.0

    @property
    def page_box(self) -> BoundingBox:
        return BoundingBox(0.0, 0.0, self.width, self.height)

    def px_to_points(self, x0: float, y0: float, x1: float, y1: float) -> BoundingBox:
        """Convert a pixel-space box in :attr:`raster` to a PDF-point box."""
        s = self.raster_scale or 1.0
        return BoundingBox(x0 / s, y0 / s, x1 / s, y1 / s)


class OcrEngine(ABC):
    """Pluggable OCR backend (requirement 3).

    Implementations recognise text in a raster image and return words in **pixel**
    coordinates of that image; the orchestrator scales them to PDF points.
    """

    #: Stable identifier recorded on every produced block/word.
    name: str = "abstract"

    @abstractmethod
    def recognize(self, image: NDArray, *, languages: tuple[str, ...] = ("en",)) -> list[OcrWord]:
        """Return recognised words (pixel-space bboxes) for *image*."""

    def is_available(self) -> bool:
        """Whether this backend can actually run (library + native binary present)."""
        return True


class LayoutAnalyzer(ABC):
    """Groups words into role-tagged blocks and detects columns (requirements 2, 7)."""

    @abstractmethod
    def analyze(self, context: PageContext) -> "LayoutResult":
        ...


@dataclass
class LayoutResult:
    blocks: list[TextBlock] = field(default_factory=list)
    columns: list[BoundingBox] = field(default_factory=list)


class TableExtractor(ABC):
    """Detects tables and returns them structured (requirement 6)."""

    @abstractmethod
    def extract(self, context: PageContext) -> list[Table]:
        ...


class StampDetector(ABC):
    """Detects round/rectangular stamps (requirement 8)."""

    @abstractmethod
    def detect(self, context: PageContext) -> list[Stamp]:
        ...


class SignatureDetector(ABC):
    """Detects signature regions (requirement 9)."""

    @abstractmethod
    def detect(self, context: PageContext) -> list[Signature]:
        ...


class ImageDetector(ABC):
    """Detects embedded images and their metadata (requirement 10)."""

    @abstractmethod
    def detect(self, context: PageContext) -> list[ImageRegion]:
        ...
