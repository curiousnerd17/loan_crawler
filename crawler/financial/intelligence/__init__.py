"""Financial Intelligence Engine.

Extracts, normalizes, validates and explains the financial values in loan documents
for downstream Risk / Knowledge-Graph / Borrower-Explanation consumers. A *new*
package alongside the frozen legacy ``crawler.financial.engine`` (``FinancialExtractor``),
which is left untouched.

Public API::

    from crawler.financial.intelligence import FinancialIntelligenceEngine
    engine = FinancialIntelligenceEngine()
    result = engine.analyze(clause_document, document_type="KFS")   # Clause Intelligence output
    comparison = engine.compare([kfs_result, mitc_result])          # cross-document
"""

from __future__ import annotations

from .calculator import DerivedCalculator
from .config import load_field_rules
from .engine import FinancialIntelligenceEngine, get_default_engine
from .extractor import RuleBasedFieldExtractor
from .interfaces import Calculator, ClauseView, FieldExtractor, Validator
from .models import (
    CrossDocFinancialFinding,
    FinancialComparison,
    FinancialDocument,
    FinancialEvidence,
    FinancialField,
    FinancialRelationship,
    ValidationFinding,
)
from .normalization import ValueNormalizer, ValueToken, annualize
from .taxonomy import (
    Currency,
    FinancialFieldType,
    FinancialRelationshipType,
    RateBasis,
    ValueKind,
)
from .validation import FinancialValidator

__all__ = [
    # engine
    "FinancialIntelligenceEngine",
    "get_default_engine",
    # interfaces (extension points)
    "FieldExtractor",
    "Calculator",
    "Validator",
    "ClauseView",
    # default strategies
    "RuleBasedFieldExtractor",
    "DerivedCalculator",
    "FinancialValidator",
    # normalization
    "ValueNormalizer",
    "ValueToken",
    "annualize",
    # taxonomy
    "FinancialFieldType",
    "ValueKind",
    "Currency",
    "RateBasis",
    "FinancialRelationshipType",
    # models
    "FinancialField",
    "FinancialDocument",
    "FinancialComparison",
    "FinancialEvidence",
    "FinancialRelationship",
    "ValidationFinding",
    "CrossDocFinancialFinding",
    # config
    "load_field_rules",
]
