"""Post-classification analyzers (requirements 6, 7, 8, 10).

Each analyzer does one job and is independently testable / injectable:

* :class:`ValueExtractor`   — pulls comparable numbers (%, ₹, days, months) per clause.
* :class:`DuplicateMerger`  — merges the same clause repeated across pages (req 8).
* :class:`ContradictionDetector` — flags conflicting values within a document (req 10).
* :class:`RelationshipDetector`  — links clauses (depends_on/overrides/… ) (req 7).
* :class:`RbiMapper`        — maps clauses to RBI refs + missing mandatory (req 6, 9).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from .config import RbiConfig, load_rbi_rules
from .models import Clause, ClauseRelationship, Contradiction, MissingClause
from .taxonomy import ClauseType, RelationshipType

try:  # optional, faster fuzzy matcher
    from rapidfuzz.fuzz import ratio as _fuzz_ratio

    def _similar(a: str, b: str) -> float:
        return _fuzz_ratio(a, b) / 100.0
except Exception:  # pragma: no cover
    def _similar(a: str, b: str) -> float:
        return SequenceMatcher(None, a, b).ratio()


# --------------------------------------------------------------------------- #
# Value extraction
# --------------------------------------------------------------------------- #

_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s*cent|percent)", re.IGNORECASE)
_AMOUNT = re.compile(r"(?:rs\.?|inr|₹)\s*([\d,]+(?:\.\d{1,2})?)", re.IGNORECASE)
_DAYS = re.compile(r"(\d+)\s*days?", re.IGNORECASE)
_MONTHS = re.compile(r"(\d+)\s*months?", re.IGNORECASE)

# Rate-period detection so percentages are compared on a common (annualized) basis.
_PER_MONTH = re.compile(r"per\s*month|per\s*mensem|p\.?\s*m\.?|monthly", re.IGNORECASE)
_PER_ANNUM = re.compile(r"per\s*annum|per\s*year|yearly|annual(?:ly|i[sz]ed)?|p\.?\s*a\.?", re.IGNORECASE)


def annualize_percent(value: float, text: str) -> float:
    """Normalize a percentage to a per-annum basis (requirement M1).

    "2% per month" → 24.0; "24% per annum"/"yearly"/"annualized" → 24.0; an
    unspecified basis is treated as already annual. This makes equal rates quoted
    on different bases compare equal, preventing false contradictions.
    """
    if _PER_MONTH.search(text) and not _PER_ANNUM.search(text):
        return round(value * 12.0, 6)
    return value

#: Which comparable fields matter for which clause types (drives contradictions).
VALUE_FIELDS: dict[ClauseType, list[tuple[str, re.Pattern[str]]]] = {
    ClauseType.INTEREST: [("percent", _PERCENT)],
    ClauseType.PENAL_INTEREST: [("percent", _PERCENT)],
    ClauseType.FORECLOSURE: [("percent", _PERCENT)],
    ClauseType.PREPAYMENT: [("percent", _PERCENT)],
    ClauseType.PROCESSING_FEE: [("percent", _PERCENT), ("amount", _AMOUNT)],
    ClauseType.CHARGES: [("amount", _AMOUNT)],
    ClauseType.EMI: [("amount", _AMOUNT)],
    ClauseType.INSURANCE: [("amount", _AMOUNT)],
    ClauseType.REPAYMENT: [("months", _MONTHS)],
    ClauseType.DELAY: [("days", _DAYS)],
    ClauseType.DEFAULT: [("days", _DAYS)],
    ClauseType.RECOVERY: [("days", _DAYS)],
}


class ValueExtractor:
    """Extract comparable numeric values from a clause's text."""

    def extract(self, clause: Clause) -> dict[str, float]:
        values: dict[str, float] = {}
        for field, pattern in VALUE_FIELDS.get(clause.clause_type, []):
            match = pattern.search(clause.normalized_text)
            if match:
                try:
                    values[field] = float(match.group(1).replace(",", ""))
                except ValueError:
                    continue
        return values


# --------------------------------------------------------------------------- #
# Duplicate merging (requirement 8)
# --------------------------------------------------------------------------- #


@dataclass
class DuplicateMerger:
    similarity_threshold: float = 0.85

    def merge(self, clauses: list[Clause]) -> list[Clause]:
        kept: list[Clause] = []
        for clause in clauses:
            duplicate_of = None
            for rep in kept:
                if rep.clause_type != clause.clause_type:
                    continue
                # Clauses that share a field but disagree on its value are NOT
                # duplicates — they are a contradiction (req 10). Never merge them,
                # or the conflict would be silently hidden.
                if self._values_conflict(rep, clause):
                    continue
                if _similar(rep.normalized_text, clause.normalized_text) >= self.similarity_threshold:
                    duplicate_of = rep
                    break
            if duplicate_of is None:
                kept.append(clause)
                continue
            for page in clause.source_pages:          # retain all page references
                if page not in duplicate_of.source_pages:
                    duplicate_of.source_pages.append(page)
            duplicate_of.source_pages.sort()
            if duplicate_of.source_page is None and clause.source_page is not None:
                duplicate_of.source_page = clause.source_page
        return kept

    @staticmethod
    def _values_conflict(a: Clause, b: Clause) -> bool:
        for field, value in a.extracted_values.items():
            if field in b.extracted_values and b.extracted_values[field] != value:
                return True
        return False


# --------------------------------------------------------------------------- #
# Contradiction detection (requirement 10)
# --------------------------------------------------------------------------- #


class ContradictionDetector:
    """Flag clauses of the same type that disagree on a comparable value."""

    def detect(self, clauses: list[Clause]) -> list[Contradiction]:
        out: list[Contradiction] = []
        by_type: dict[ClauseType, list[Clause]] = {}
        for clause in clauses:
            by_type.setdefault(clause.clause_type, []).append(clause)

        for clause_type, group in by_type.items():
            for field, _pattern in VALUE_FIELDS.get(clause_type, []):
                # (clause, raw value, comparable value) — percentages are compared
                # on a common annualized basis so unit differences aren't false
                # contradictions (M1).
                valued = [
                    (c, c.extracted_values[field], self._comparable(field, c))
                    for c in group
                    if field in c.extracted_values
                ]
                if len(valued) < 2:
                    continue
                anchor, anchor_raw, anchor_cmp = valued[0]
                for clause, raw, cmp_value in valued[1:]:
                    if cmp_value != anchor_cmp:
                        out.append(
                            Contradiction(
                                clause_type=clause_type,
                                field=field,
                                clause_id_a=anchor.clause_id,
                                value_a=anchor_raw,
                                clause_id_b=clause.clause_id,
                                value_b=raw,
                                detail=(
                                    f"{clause_type.value} {field} differs: {anchor_raw} vs {raw} "
                                    f"(annualized {anchor_cmp} vs {cmp_value})"
                                    if field == "percent"
                                    else f"{clause_type.value} {field} differs: {anchor_raw} vs {raw}"
                                ),
                            )
                        )
        return out

    @staticmethod
    def _comparable(field: str, clause: Clause) -> float:
        value = clause.extracted_values[field]
        return annualize_percent(value, clause.normalized_text) if field == "percent" else value


# --------------------------------------------------------------------------- #
# Relationship detection (requirement 7)
# --------------------------------------------------------------------------- #

_REFERENCE = re.compile(
    r"(subject to|notwithstanding|in addition to|pursuant to|as per|refer(?:red)? to|under)?\s*"
    r"(?:clause|section|para(?:graph)?|article)\s+(\d{1,3}(?:\.\d{1,3}){0,3})",
    re.IGNORECASE,
)


class RelationshipDetector:
    """Link clauses by the cross-references found in their text."""

    def detect(self, clauses: list[Clause]) -> None:
        by_path: dict[str, Clause] = {c.path: c for c in clauses if c.path}
        for clause in clauses:
            for match in _REFERENCE.finditer(clause.normalized_text):
                prefix = (match.group(1) or "").lower()
                target = by_path.get(match.group(2))
                if target is None or target.clause_id == clause.clause_id:
                    continue
                clause.relationships.append(
                    ClauseRelationship(
                        type=self._relationship_for(prefix),
                        target_clause_id=target.clause_id,
                        reason=match.group(0).strip(),
                    )
                )

    @staticmethod
    def _relationship_for(prefix: str) -> RelationshipType:
        if "subject to" in prefix or "pursuant to" in prefix:
            return RelationshipType.DEPENDS_ON
        if "notwithstanding" in prefix:
            return RelationshipType.OVERRIDES
        if "in addition to" in prefix:
            return RelationshipType.EXTENDS
        return RelationshipType.REFERENCES


# --------------------------------------------------------------------------- #
# RBI mapping (requirements 6, 9)
# --------------------------------------------------------------------------- #


@dataclass
class RbiMapper:
    rules_path: str | None = None

    @property
    def config(self) -> RbiConfig:
        return load_rbi_rules(self.rules_path)

    def annotate(self, clauses: list[Clause]) -> None:
        cfg = self.config
        for clause in clauses:
            ref = cfg.reference_for(clause.clause_type)
            if ref and ref not in clause.rbi_references:
                clause.rbi_references.append(ref)

    def missing_mandatory(self, document_type: str, present: set[ClauseType]) -> list[MissingClause]:
        cfg = self.config
        missing: list[MissingClause] = []
        for clause_type in cfg.mandatory_for(document_type):
            if clause_type not in present:
                missing.append(
                    MissingClause(
                        clause_type=clause_type,
                        rbi_reference=cfg.reference_for(clause_type),
                        reason=f"{clause_type.value} is mandatory for {document_type} documents but was not found.",
                    )
                )
        return missing
