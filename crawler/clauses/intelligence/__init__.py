"""Clause Intelligence Engine.

Understands loan-document clauses — segments, classifies, normalizes, explains and
validates them — for downstream Financial / Risk / Knowledge-Graph / Borrower
consumers. It is a *new* package living alongside the frozen legacy
``crawler.clauses.engine`` (``extract_clauses``), which is left untouched.

Public API::

    from crawler.clauses.intelligence import ClauseIntelligenceEngine
    engine = ClauseIntelligenceEngine()
    result = engine.analyze(ocr_document, document_type="KFS")   # OCR output model
    result = engine.analyze_text(text, document_type="KFS")      # or raw text
    comparison = engine.compare([kfs_result, mitc_result])       # multi-document
"""

from __future__ import annotations

from .analysis import (
    ContradictionDetector,
    DuplicateMerger,
    RbiMapper,
    RelationshipDetector,
    ValueExtractor,
)
from .classifier import RuleBasedClauseClassifier
from .config import load_clause_rules, load_rbi_rules
from .engine import ClauseIntelligenceEngine, get_default_engine
from .interfaces import ClauseClassifier, ClauseSegment, ClauseSegmenter, Classification, SourceLine
from .models import (
    Clause,
    ClauseComparison,
    ClauseDocument,
    ClauseRelationship,
    Contradiction,
    CrossDocumentFinding,
    Evidence,
    MissingClause,
)
from .normalization import ClauseNormalizer, normalize_text
from .segmentation import StructuralSegmenter
from .taxonomy import ClauseType, RelationshipType

__all__ = [
    # engine
    "ClauseIntelligenceEngine",
    "get_default_engine",
    # interfaces (extension points)
    "ClauseSegmenter",
    "ClauseClassifier",
    "ClauseSegment",
    "Classification",
    "SourceLine",
    # default strategies
    "StructuralSegmenter",
    "RuleBasedClauseClassifier",
    # analyzers
    "ValueExtractor",
    "DuplicateMerger",
    "ContradictionDetector",
    "RelationshipDetector",
    "RbiMapper",
    # normalization
    "ClauseNormalizer",
    "normalize_text",
    # taxonomy + models
    "ClauseType",
    "RelationshipType",
    "Clause",
    "ClauseDocument",
    "ClauseComparison",
    "ClauseRelationship",
    "CrossDocumentFinding",
    "Contradiction",
    "MissingClause",
    "Evidence",
    # config
    "load_clause_rules",
    "load_rbi_rules",
]
