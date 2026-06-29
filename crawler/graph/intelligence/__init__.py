"""Knowledge Graph Intelligence Engine.

Transforms the **structured** outputs of the frozen phases — ``ClassificationResult``,
``OcrDocument``, ``ClauseDocument``, ``FinancialDocument`` and ``RiskDocument`` — into
an explainable, deterministic :class:`GraphDocument` of typed nodes and relationships.
It consumes only structured intelligence: it never parses PDFs, OCRs, classifies,
extracts clauses/financials or scores risk (those phases are complete and untouched).

Public API::

    from crawler.graph.intelligence import KnowledgeGraphEngine
    engine = KnowledgeGraphEngine()

    graph = engine.build(                       # one document
        classification=classification_result,
        clause=clause_document,
        financial=financial_document,
        risk=risk_document,
        reference="kfs.pdf",
    )
    graph.to_dict()                             # JSON-serialisable
    engine.serialize(graph, "cypher")           # Neo4j export
    engine.serialize(graph, "graphrag")         # GraphRAG-ready document

    bundle = engine.build_documents([           # cross-document graph (req 9)
        {"clause": kfs_clause, "financial": kfs_fin, "reference": "kfs.pdf"},
        {"clause": mitc_clause, "financial": mitc_fin, "reference": "mitc.pdf"},
    ])
"""

from __future__ import annotations

from .builder import DefaultGraphBuilder
from .config import (
    EntityResolutionConfig,
    GraphConfig,
    NodeTypeRule,
    load_graph_config,
)
from .engine import KnowledgeGraphEngine, get_default_engine
from .identifiers import (
    canonical_institution,
    node_id,
    normalize_key,
    relationship_id,
    stable_hash,
)
from .interfaces import (
    BuildResult,
    ClauseView,
    EntityResolver,
    EntityView,
    FinancialView,
    GraphBuilder,
    GraphSerializer,
    GraphValidator,
    RelationshipResolver,
    RelationView,
    ResolutionResult,
    RiskView,
    SourceDocument,
)
from .models import (
    Evidence,
    GraphDocument,
    GraphStatistics,
    GraphValidationFinding,
    Node,
    Provenance,
    Relationship,
    new_node,
    new_relationship,
)
from .relationships import ConfigRelationshipResolver
from .resolution import DefaultEntityResolver
from .serialization import (
    GraphRagSerializer,
    JsonSerializer,
    Neo4jSerializer,
    NetworkXSerializer,
    default_serializers,
    to_cypher,
    to_graphrag,
    to_json,
    to_networkx,
)
from .taxonomy import ACYCLIC, SYMMETRIC, NodeType, RelationshipType
from .validation import DefaultGraphValidator

__all__ = [
    # engine
    "KnowledgeGraphEngine",
    "get_default_engine",
    # interfaces (extension points — requirement 8)
    "GraphBuilder",
    "EntityResolver",
    "RelationshipResolver",
    "GraphValidator",
    "GraphSerializer",
    # neutral input views
    "SourceDocument",
    "ClauseView",
    "FinancialView",
    "RiskView",
    "EntityView",
    "RelationView",
    "BuildResult",
    "ResolutionResult",
    # default strategies
    "DefaultGraphBuilder",
    "DefaultEntityResolver",
    "ConfigRelationshipResolver",
    "DefaultGraphValidator",
    # taxonomy
    "NodeType",
    "RelationshipType",
    "SYMMETRIC",
    "ACYCLIC",
    # models
    "GraphDocument",
    "Node",
    "Relationship",
    "Provenance",
    "Evidence",
    "GraphValidationFinding",
    "GraphStatistics",
    "new_node",
    "new_relationship",
    # identifiers (deterministic IDs — requirement 1)
    "node_id",
    "relationship_id",
    "stable_hash",
    "normalize_key",
    "canonical_institution",
    # serialization (requirement 11)
    "JsonSerializer",
    "NetworkXSerializer",
    "Neo4jSerializer",
    "GraphRagSerializer",
    "default_serializers",
    "to_json",
    "to_networkx",
    "to_cypher",
    "to_graphrag",
    # config
    "load_graph_config",
    "GraphConfig",
    "NodeTypeRule",
    "EntityResolutionConfig",
]
