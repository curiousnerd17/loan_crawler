"""Risk Intelligence Engine.

Transforms the structured outputs of Clause Intelligence (``ClauseDocument``) and
Financial Intelligence (``FinancialDocument``) into explainable borrower risk. It
consumes only structured intelligence — it never parses OCR or raw PDFs
(requirement 1). A *new* package alongside the frozen legacy ``crawler.risk.engine``
(``assess_risk``), which is left untouched.

Public API::

    from crawler.risk.intelligence import RiskIntelligenceEngine
    engine = RiskIntelligenceEngine()
    result = engine.analyze(clause_document, financial_document, document_type="KFS")
    comparison = engine.compare([kfs_risk, mitc_risk])           # cross-document
"""

from __future__ import annotations

from .aggregator import WeightedRiskAggregator
from .analyzer import RuleBasedRiskAnalyzer
from .config import load_risk_rules, load_risk_weights
from .engine import RiskIntelligenceEngine, get_default_engine
from .interfaces import (
    ClauseRef,
    FinancialRef,
    RiskAggregator,
    RiskAnalyzer,
    RiskInput,
    RiskValidator,
)
from .models import (
    CrossRiskFinding,
    Risk,
    RiskComparison,
    RiskDocument,
    RiskEvidence,
    RiskRelationship,
    RiskSummary,
    RiskValidationFinding,
)
from .summary import build_summary
from .taxonomy import RiskLevel, RiskRelationshipType, RiskType
from .validation import DefaultRiskValidator

__all__ = [
    # engine
    "RiskIntelligenceEngine",
    "get_default_engine",
    # interfaces (extension points)
    "RiskAnalyzer",
    "RiskAggregator",
    "RiskValidator",
    "RiskInput",
    "ClauseRef",
    "FinancialRef",
    # default strategies
    "RuleBasedRiskAnalyzer",
    "WeightedRiskAggregator",
    "DefaultRiskValidator",
    "build_summary",
    # taxonomy
    "RiskType",
    "RiskLevel",
    "RiskRelationshipType",
    # models
    "Risk",
    "RiskEvidence",
    "RiskRelationship",
    "RiskDocument",
    "RiskComparison",
    "RiskSummary",
    "RiskValidationFinding",
    "CrossRiskFinding",
    # config
    "load_risk_rules",
    "load_risk_weights",
]
