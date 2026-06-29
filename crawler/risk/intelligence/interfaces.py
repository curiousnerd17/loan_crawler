"""Extension points for the Risk Intelligence Engine (requirement 10).

Analysis, aggregation and validation are abstract strategies injected into the
engine; a future ML/LLM analyzer implements :class:`RiskAnalyzer` and is injected
without any downstream change. ``RiskInput`` is the neutral view the engine builds
from the frozen Clause + Financial documents, so the strategies never import or
couple to those packages (requirement 1: consume structured outputs only).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

from .models import Risk, RiskValidationFinding
from .taxonomy import RiskLevel


@dataclass(frozen=True)
class ClauseRef:
    clause_id: str
    clause_type: str
    confidence: float = 1.0
    source_page: Optional[int] = None


@dataclass(frozen=True)
class FinancialRef:
    field_id: str
    field_type: str
    value: Optional[float]
    annualized: Optional[float]
    confidence: float = 1.0
    derived: bool = False
    source_clause: str = ""
    source_page: Optional[int] = None

    def metric(self, name: str) -> Optional[float]:
        if name == "annualized":
            return self.annualized if self.annualized is not None else self.value
        return self.value


@dataclass
class RiskInput:
    """Everything the analyzer needs, distilled from the structured documents."""

    document_reference: str
    document_type: str
    clauses: list[ClauseRef] = field(default_factory=list)
    financials: list[FinancialRef] = field(default_factory=list)
    missing_disclosures: list[str] = field(default_factory=list)
    contradictions: int = 0
    validation_kinds: list[str] = field(default_factory=list)

    def clause_types(self) -> set[str]:
        return {c.clause_type for c in self.clauses}

    def clauses_of(self, clause_type: str) -> list[ClauseRef]:
        return [c for c in self.clauses if c.clause_type == clause_type]

    def financials_of(self, field_type: str) -> list[FinancialRef]:
        return [f for f in self.financials if f.field_type == field_type]


class RiskAnalyzer(ABC):
    """Turns a :class:`RiskInput` into explainable risks (requirements 2, 4)."""

    name: str = "abstract"

    @abstractmethod
    def analyze(self, data: RiskInput) -> list[Risk]:
        ...


class RiskAggregator(ABC):
    """Aggregates risks into an overall score and level (requirement 6)."""

    @abstractmethod
    def aggregate(self, risks: list[Risk]) -> tuple[float, RiskLevel]:
        ...


class RiskValidator(ABC):
    """Detects impossible / inconsistent situations (requirement 9)."""

    @abstractmethod
    def validate(self, data: RiskInput, risks: list[Risk]) -> list[RiskValidationFinding]:
        ...
