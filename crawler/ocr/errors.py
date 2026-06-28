"""Exception types for the OCR Intelligence Engine.

The public entry point (:meth:`OcrIntelligenceEngine.extract_document`) never lets
these escape — it catches them and returns a degraded :class:`OcrDocument` with an
appropriate ``status`` so the crawler is never crashed by a bad file. They are
raised by the lower layers (PDF analysis, engines) and handled centrally.
"""

from __future__ import annotations


class OcrError(Exception):
    """Base class for all OCR engine errors."""


class CorruptedPdfError(OcrError):
    """The PDF could not be opened/parsed (truncated, not a PDF, damaged xref)."""


class EncryptedPdfError(OcrError):
    """The PDF is password-protected and cannot be read without a password."""


class OcrEngineUnavailable(OcrError):
    """A requested OCR backend (its library or native binary) is not installed."""
