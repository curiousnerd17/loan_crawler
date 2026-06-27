from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import fitz  # PyMuPDF

try:
    import pdfplumber
except Exception:  # pragma: no cover - optional dependency.
    pdfplumber = None


@dataclass(frozen=True)
class ExtractionResult:
    raw_text: str
    page_count: int
    pages: list[dict]
    extraction_method: str


def _extract_with_pymupdf(path: Path) -> ExtractionResult:
    doc = fitz.open(str(path))
    pages: list[dict] = []
    parts: list[str] = []
    for idx, page in enumerate(doc, start=1):
        page_text = page.get_text("text") or ""
        parts.append(page_text)
        pages.append(
            {
                "page_number": idx,
                "char_count": len(page_text.strip()),
                "width": page.rect.width,
                "height": page.rect.height,
                "method": "pymupdf",
                "text": page_text,
            }
        )
    return ExtractionResult("\n".join(parts), len(doc), pages, "pymupdf")


def _extract_with_pdfplumber(path: Path) -> ExtractionResult | None:
    if pdfplumber is None:
        return None
    pages: list[dict] = []
    parts: list[str] = []
    with pdfplumber.open(str(path)) as pdf:
        for idx, page in enumerate(pdf.pages, start=1):
            page_text = page.extract_text() or ""
            parts.append(page_text)
            pages.append(
                {
                    "page_number": idx,
                    "char_count": len(page_text.strip()),
                    "width": page.width,
                    "height": page.height,
                    "method": "pdfplumber",
                    "text": page_text,
                }
            )
    return ExtractionResult("\n".join(parts), len(pages), pages, "pdfplumber")


def extract_pdf(path: str | Path, fallback_threshold: int = 300) -> ExtractionResult:
    pdf_path = Path(path)
    primary = _extract_with_pymupdf(pdf_path)
    if len(primary.raw_text.strip()) >= fallback_threshold:
        return primary
    fallback = _extract_with_pdfplumber(pdf_path)
    if fallback and len(fallback.raw_text.strip()) > len(primary.raw_text.strip()):
        return fallback
    return primary


def extract_pdf_text(path):
    return extract_pdf(path).raw_text
