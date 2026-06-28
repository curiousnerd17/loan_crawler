"""Structured output model for the OCR Intelligence Engine (requirement 12).

Downstream consumers (Clause / Financial / Risk / Knowledge Graph) must work
against these typed objects and **never** parse raw OCR strings. Every object is
JSON-serialisable via ``to_dict`` so the result can be persisted or shipped across
process boundaries unchanged.

Coordinate system
-----------------
All bounding boxes are in **PDF points** (1/72 inch) with a top-left origin — the
same space PyMuPDF reports text in — regardless of whether the text came from the
embedded text layer or from OCR of a rendered raster. OCR pixel boxes are scaled
back to points by the engine so the whole document shares one coordinate system.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


# --------------------------------------------------------------------------- #
# Enumerations
# --------------------------------------------------------------------------- #


class PdfKind(str, Enum):
    """How a whole document is sourced."""

    DIGITAL = "digital"        # every page has an embedded text layer
    SCANNED = "scanned"        # every (non-blank) page is an image needing OCR
    MIXED = "mixed"            # a mix of digital and scanned pages
    EMPTY = "empty"            # no extractable content on any page
    ENCRYPTED = "encrypted"    # password protected — could not be read
    CORRUPTED = "corrupted"    # could not be opened/parsed


class PageKind(str, Enum):
    """How a single page is sourced."""

    DIGITAL = "digital"
    SCANNED = "scanned"
    BLANK = "blank"
    ERROR = "error"            # this page failed; others may still be fine


class BlockRole(str, Enum):
    """The structural role of a text block on the page (requirements 2, 7)."""

    BODY = "body"
    HEADER = "header"
    FOOTER = "footer"
    PAGE_NUMBER = "page_number"
    SIDE_NOTE = "side_note"
    TABLE = "table"            # placeholder role for a table region in the flow
    CAPTION = "caption"


class StampKind(str, Enum):
    ROUND = "round"
    RECTANGULAR = "rectangular"
    UNKNOWN = "unknown"


# --------------------------------------------------------------------------- #
# Geometry
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class BoundingBox:
    """Axis-aligned rectangle in PDF points, top-left origin."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    def scaled(self, factor: float) -> "BoundingBox":
        """Return a copy scaled by *factor* (used for px→pt conversion)."""
        return BoundingBox(self.x0 * factor, self.y0 * factor, self.x1 * factor, self.y1 * factor)

    def union(self, other: "BoundingBox") -> "BoundingBox":
        return BoundingBox(
            min(self.x0, other.x0),
            min(self.y0, other.y0),
            max(self.x1, other.x1),
            max(self.y1, other.y1),
        )

    def to_dict(self) -> dict:
        return {"x0": round(self.x0, 2), "y0": round(self.y0, 2), "x1": round(self.x1, 2), "y1": round(self.y1, 2)}


# --------------------------------------------------------------------------- #
# Recognised primitives
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class OcrWord:
    """A single recognised (or embedded) word with geometry and confidence."""

    text: str
    confidence: float
    bbox: BoundingBox
    engine: str = "pymupdf"

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "confidence": round(self.confidence, 4),
            "bbox": self.bbox.to_dict(),
            "engine": self.engine,
        }


@dataclass
class TextBlock:
    """A line/paragraph of text. Carries everything required by requirement 5."""

    text: str
    confidence: float
    bbox: BoundingBox
    page_number: int
    ocr_engine: str = "pymupdf"
    role: BlockRole = BlockRole.BODY
    language: Optional[str] = None
    column: int = 0
    reading_order: int = -1
    words: list[OcrWord] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "confidence": round(self.confidence, 4),
            "bbox": self.bbox.to_dict(),
            "page_number": self.page_number,
            "ocr_engine": self.ocr_engine,
            "role": self.role.value,
            "language": self.language,
            "column": self.column,
            "reading_order": self.reading_order,
        }


@dataclass
class TableCell:
    text: str
    row: int
    col: int
    bbox: BoundingBox
    confidence: float = 1.0

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "row": self.row,
            "col": self.col,
            "bbox": self.bbox.to_dict(),
            "confidence": round(self.confidence, 4),
        }


@dataclass
class Table:
    """A detected table kept structured — never flattened to text (requirement 6)."""

    bbox: BoundingBox
    page_number: int
    n_rows: int
    n_cols: int
    cells: list[TableCell] = field(default_factory=list)
    confidence: float = 1.0
    detector: str = "vector_grid"
    #: Position of this table within the page reading order (requirement 4).
    reading_order: int = -1

    @property
    def rows(self) -> list[list[str]]:
        """Dense 2-D text grid reconstructed from cells."""
        grid = [["" for _ in range(self.n_cols)] for _ in range(self.n_rows)]
        for c in self.cells:
            if 0 <= c.row < self.n_rows and 0 <= c.col < self.n_cols:
                grid[c.row][c.col] = c.text
        return grid

    def to_dict(self) -> dict:
        return {
            "bbox": self.bbox.to_dict(),
            "page_number": self.page_number,
            "n_rows": self.n_rows,
            "n_cols": self.n_cols,
            "rows": self.rows,
            "cells": [c.to_dict() for c in self.cells],
            "confidence": round(self.confidence, 4),
            "detector": self.detector,
            "reading_order": self.reading_order,
        }


@dataclass
class Stamp:
    """A round/rectangular stamp; its text is kept separate from body (requirement 8)."""

    bbox: BoundingBox
    page_number: int
    kind: StampKind = StampKind.UNKNOWN
    text: str = ""
    confidence: float = 0.0

    def to_dict(self) -> dict:
        return {
            "bbox": self.bbox.to_dict(),
            "page_number": self.page_number,
            "kind": self.kind.value,
            "text": self.text,
            "confidence": round(self.confidence, 4),
        }


@dataclass
class Signature:
    """A detected signature region — never OCR'd as document text (requirement 9)."""

    bbox: BoundingBox
    page_number: int
    confidence: float = 0.0

    def to_dict(self) -> dict:
        return {
            "bbox": self.bbox.to_dict(),
            "page_number": self.page_number,
            "confidence": round(self.confidence, 4),
        }


@dataclass
class ImageRegion:
    """An embedded raster image with metadata (requirement 10)."""

    bbox: BoundingBox
    page_number: int
    width: int = 0
    height: int = 0
    colorspace: Optional[str] = None
    has_text: bool = False
    ocr_text: str = ""

    def to_dict(self) -> dict:
        return {
            "bbox": self.bbox.to_dict(),
            "page_number": self.page_number,
            "width": self.width,
            "height": self.height,
            "colorspace": self.colorspace,
            "has_text": self.has_text,
            "ocr_text": self.ocr_text,
        }


# --------------------------------------------------------------------------- #
# Page + document
# --------------------------------------------------------------------------- #


@dataclass
class OcrPage:
    page_number: int
    kind: PageKind
    width: float
    height: float
    rotation: int = 0
    language: str = "en"
    confidence: float = 0.0
    text_blocks: list[TextBlock] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    stamps: list[Stamp] = field(default_factory=list)
    signatures: list[Signature] = field(default_factory=list)
    images: list[ImageRegion] = field(default_factory=list)
    columns: list[BoundingBox] = field(default_factory=list)

    @property
    def reading_order(self) -> list[TextBlock]:
        """Body+structural blocks sorted into human reading order (requirement 4)."""
        return sorted(self.text_blocks, key=lambda b: (b.reading_order if b.reading_order >= 0 else 1 << 30))

    @property
    def body_text(self) -> str:
        """Reading-ordered text of non-header/footer/page-number blocks."""
        keep = {BlockRole.BODY, BlockRole.CAPTION, BlockRole.SIDE_NOTE}
        return "\n".join(b.text for b in self.reading_order if b.role in keep and b.text.strip())

    @property
    def full_text(self) -> str:
        """All block text in reading order (including header/footer)."""
        return "\n".join(b.text for b in self.reading_order if b.text.strip())

    def to_dict(self) -> dict:
        return {
            "page_number": self.page_number,
            "kind": self.kind.value,
            "width": round(self.width, 2),
            "height": round(self.height, 2),
            "rotation": self.rotation,
            "language": self.language,
            "confidence": round(self.confidence, 4),
            "n_columns": len(self.columns),
            "columns": [c.to_dict() for c in self.columns],
            "text_blocks": [b.to_dict() for b in self.reading_order],
            "tables": [t.to_dict() for t in self.tables],
            "stamps": [s.to_dict() for s in self.stamps],
            "signatures": [s.to_dict() for s in self.signatures],
            "images": [i.to_dict() for i in self.images],
        }


@dataclass
class OcrDocument:
    """The engine's complete, structured verdict for one PDF (requirement 12)."""

    status: str                     # "ok" | "empty" | "encrypted" | "corrupted" | "error"
    pdf_kind: PdfKind
    page_count: int
    language: str = "en"
    confidence: float = 0.0
    pages: list[OcrPage] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def full_text(self) -> str:
        return "\n\n".join(p.full_text for p in self.pages if p.full_text.strip())

    @property
    def body_text(self) -> str:
        return "\n\n".join(p.body_text for p in self.pages if p.body_text.strip())

    @property
    def all_tables(self) -> list[Table]:
        return [t for p in self.pages for t in p.tables]

    @property
    def all_stamps(self) -> list[Stamp]:
        return [s for p in self.pages for s in p.stamps]

    @property
    def all_signatures(self) -> list[Signature]:
        return [s for p in self.pages for s in p.signatures]

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "pdf_kind": self.pdf_kind.value,
            "page_count": self.page_count,
            "language": self.language,
            "confidence": round(self.confidence, 4),
            "metadata": self.metadata,
            "pages": [p.to_dict() for p in self.pages],
        }
