"""Result data model for the classification engine.

The model satisfies several production requirements at once:

* **Rich, explainable predictions** — each :class:`ClassPrediction` records its
  confidence, a human-readable ``reasoning`` string and a list of :class:`Evidence`
  items. Every evidence item names the *source signal*, the *matched rule* and the
  concrete *matched text*.
* **Multi-label** — :class:`ClassificationResult` stores *tuples* of predictions
  for each taxonomy (document type, institution, product). Consumers that only
  want one label use the ``document_type`` / ``institution`` / ``product``
  convenience properties, which return the highest-confidence prediction.
* **Versionable** — the result carries ``schema_version`` and ``ruleset_version``
  and serializes them via :meth:`ClassificationResult.as_dict`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .version import RULESET_VERSION, SCHEMA_VERSION

UNKNOWN_DOCUMENT = "UNKNOWN"
UNKNOWN_INSTITUTION = "Unknown"
UNKNOWN_PRODUCT = "UNKNOWN"


@dataclass(frozen=True)
class Evidence:
    """A single concrete reason a label was predicted.

    Attributes
    ----------
    signal:
        Which input signal matched — e.g. ``filename``, ``url``, ``title``,
        ``headings``, ``metadata``, ``repeated_phrases``, ``text`` or
        ``institution_profile``.
    rule:
        The rule that fired, prefixed by kind — e.g. ``pattern:\\bkfs\\b``,
        ``keyword:key facts statement``, ``url_hint:sanction`` or ``profile:bank``.
    matched_text:
        The exact substring (or token) that triggered the match.
    """

    signal: str
    rule: str
    matched_text: str

    def as_dict(self) -> dict:
        return {"signal": self.signal, "rule": self.rule, "matched_text": self.matched_text}


@dataclass(frozen=True)
class ClassPrediction:
    """A predicted label for one taxonomy, with full explainability."""

    label: str
    confidence: float
    evidence: tuple[Evidence, ...] = ()
    reasoning: str = ""

    @property
    def source_signals(self) -> tuple[str, ...]:
        """Distinct signals that contributed, preserving first-seen order."""
        return tuple(dict.fromkeys(e.signal for e in self.evidence))

    @property
    def matched_rules(self) -> tuple[str, ...]:
        """Distinct rules that fired."""
        return tuple(dict.fromkeys(e.rule for e in self.evidence))

    @property
    def matched_text(self) -> tuple[str, ...]:
        """Distinct matched substrings."""
        return tuple(dict.fromkeys(e.matched_text for e in self.evidence))

    def as_dict(self) -> dict:
        return {
            "label": self.label,
            "confidence": round(self.confidence, 4),
            "evidence": [e.as_dict() for e in self.evidence],
            "matched_text": list(self.matched_text),
            "matched_rules": list(self.matched_rules),
            "source_signals": list(self.source_signals),
            "reasoning": self.reasoning,
        }


def _unknown(label: str, reasoning: str = "") -> ClassPrediction:
    return ClassPrediction(label=label, confidence=0.0, evidence=(), reasoning=reasoning)


@dataclass(frozen=True)
class ClassificationResult:
    """The engine's verdict for a single document.

    Each taxonomy is a *tuple* of predictions ordered by descending confidence
    (multi-label). The convenience properties expose the primary (top) prediction
    for callers that need a single value, and always return a well-formed
    ``UNKNOWN`` prediction when nothing matched.
    """

    document_types: tuple[ClassPrediction, ...] = ()
    institutions: tuple[ClassPrediction, ...] = ()
    products: tuple[ClassPrediction, ...] = ()
    classifier: str = "rule_based"
    schema_version: str = SCHEMA_VERSION
    ruleset_version: str = RULESET_VERSION

    @property
    def document_type(self) -> ClassPrediction:
        return self.document_types[0] if self.document_types else _unknown(UNKNOWN_DOCUMENT)

    @property
    def institution(self) -> ClassPrediction:
        return self.institutions[0] if self.institutions else _unknown(UNKNOWN_INSTITUTION)

    @property
    def product(self) -> ClassPrediction:
        return self.products[0] if self.products else _unknown(UNKNOWN_PRODUCT)

    @property
    def document_type_labels(self) -> tuple[str, ...]:
        """All predicted document-type labels (multi-label view)."""
        return tuple(p.label for p in self.document_types)

    def as_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "ruleset_version": self.ruleset_version,
            "classifier": self.classifier,
            "document_type": self.document_type.as_dict(),
            "document_types": [p.as_dict() for p in self.document_types],
            "institution": self.institution.as_dict(),
            "institutions": [p.as_dict() for p in self.institutions],
            "product": self.product.as_dict(),
            "products": [p.as_dict() for p in self.products],
        }
