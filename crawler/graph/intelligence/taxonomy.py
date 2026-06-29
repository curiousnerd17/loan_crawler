"""Canonical vocabulary for the Knowledge Graph Intelligence Engine.

The graph speaks in *canonical* node and relationship types. These enums are the
stable vocabulary that downstream consumers (Semantic Search, GraphRAG, LLM
reasoning — all later phases) depend on. They are intentionally additive and sit
alongside the frozen Classification / OCR / Clause / Financial / Risk taxonomies,
which this layer only *consumes* (via the engine's duck-typed distillation) and
never imports into the strategies.

Both enums are ``str`` subclasses so a node/edge ``type`` serialises to its plain
string value with no special handling, and both expose ``from_str`` so malformed or
unknown upstream values degrade to a well-formed ``UNKNOWN`` rather than raising
(requirement 7: never crash).
"""

from __future__ import annotations

from enum import Enum


class NodeType(str, Enum):
    """Canonical knowledge-graph node types. ``UNKNOWN`` is the fallback.

    The economic primitives (``InterestRate``/``Fee``/``Charge``/``Penalty``/
    ``Repayment``/``Collateral``) are specialisations the builder assigns to a
    financial field or clause via the config map (``data/graph_rules.json``); a
    value with no specialised mapping stays the generic ``FinancialField`` /
    ``Clause``. ``Person``/``Address``/``Date``/``Reference`` are populated from
    upstream *structured* entities only (the engine's ``entities`` channel) — this
    layer never performs NER (requirement: it never parses or extracts).
    """

    INSTITUTION = "Institution"
    DOCUMENT = "Document"
    DOCUMENT_VERSION = "DocumentVersion"
    PRODUCT = "Product"
    CLAUSE = "Clause"
    FINANCIAL_FIELD = "FinancialField"
    RISK = "Risk"
    PERSON = "Person"
    ADDRESS = "Address"
    DATE = "Date"
    CHARGE = "Charge"
    FEE = "Fee"
    INTEREST_RATE = "InterestRate"
    REPAYMENT = "Repayment"
    PENALTY = "Penalty"
    COLLATERAL = "Collateral"
    REGULATION = "Regulation"
    REFERENCE = "Reference"
    UNKNOWN = "Unknown"

    @classmethod
    def from_str(cls, value: "str | NodeType | None") -> "NodeType":
        if isinstance(value, cls):
            return value
        if not value:
            return cls.UNKNOWN
        text = str(value).strip()
        # Accept both the canonical "InterestRate" form and case-insensitive input.
        for member in cls:
            if member.value.lower() == text.lower():
                return member
        return cls.UNKNOWN


class RelationshipType(str, Enum):
    """Canonical directed relationship types. ``RELATED_TO`` is the neutral default.

    Several types are *symmetric* by nature (``related_to``/``contradicts``/
    ``duplicates``); :pyattr:`SYMMETRIC` records them so the validator does not flag
    a legitimate two-way pair as an illegal cycle (requirement 10).
    """

    CONTAINS = "contains"
    BELONGS_TO = "belongs_to"
    MENTIONS = "mentions"
    REFERENCES = "references"
    DEPENDS_ON = "depends_on"
    DERIVED_FROM = "derived_from"
    VALIDATED_BY = "validated_by"
    GENERATED_FROM = "generated_from"
    DUPLICATES = "duplicates"
    CONTRADICTS = "contradicts"
    ISSUED_BY = "issued_by"
    VERSION_OF = "version_of"
    SUPERSEDES = "supersedes"
    REQUIRES = "requires"
    HAS_CLAUSE = "has_clause"
    HAS_FINANCIAL = "has_financial"
    HAS_RISK = "has_risk"
    HAS_PRODUCT = "has_product"
    RELATED_TO = "related_to"

    @classmethod
    def from_str(cls, value: "str | RelationshipType | None") -> "RelationshipType":
        if isinstance(value, cls):
            return value
        if not value:
            return cls.RELATED_TO
        text = str(value).strip().lower()
        for member in cls:
            if member.value == text:
                return member
        return cls.RELATED_TO


#: Relationship types whose direction carries no asymmetry — a pair ``a→b`` and
#: ``b→a`` is expected and must not be reported as an illegal cycle (requirement 10).
SYMMETRIC: frozenset[RelationshipType] = frozenset(
    {RelationshipType.RELATED_TO, RelationshipType.CONTRADICTS, RelationshipType.DUPLICATES}
)

#: Relationship types that must form a DAG. A directed cycle over *only* these edge
#: types is a real modelling error (e.g. a version that supersedes its own ancestor,
#: or a value derived from itself) and is reported by the validator (requirement 10).
ACYCLIC: frozenset[RelationshipType] = frozenset(
    {
        RelationshipType.VERSION_OF,
        RelationshipType.SUPERSEDES,
        RelationshipType.DERIVED_FROM,
        RelationshipType.GENERATED_FROM,
        RelationshipType.BELONGS_TO,
    }
)
