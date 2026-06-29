"""Extension points for the Financial Intelligence Engine (requirement 11).

Extraction, calculation and validation are abstract strategies injected into the
engine. A future ML/LLM extractor implements :class:`FieldExtractor` and is passed
to the engine without any downstream change. ``ClauseView`` is the neutral input
the engine builds from a Clause Intelligence ``Clause`` — so extractors never
import or couple to the frozen clause package.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

from .models import FinancialField, ValidationFinding


@dataclass
class ClauseView:
    """A normalized clause handed to a :class:`FieldExtractor` (requirement 5)."""

    clause_id: str
    clause_type: str            # Clause Intelligence ClauseType name, e.g. "INTEREST"
    text: str                   # normalized clause text (the primary source)
    source_page: Optional[int] = None
    confidence: float = 1.0
    document_reference: str = ""
    heading: str = ""


class FieldExtractor(ABC):
    """Extracts financial fields from a single clause (requirements 1–4)."""

    name: str = "abstract"

    @abstractmethod
    def extract(self, clause: ClauseView) -> list[FinancialField]:
        ...


class Calculator(ABC):
    """Produces deterministic derived values from extracted fields (requirement 9)."""

    @abstractmethod
    def derive(self, fields: list[FinancialField]) -> list[FinancialField]:
        ...


class Validator(ABC):
    """Validates extracted fields and returns structured findings (requirement 8)."""

    @abstractmethod
    def validate(self, fields: list[FinancialField]) -> list[ValidationFinding]:
        ...
