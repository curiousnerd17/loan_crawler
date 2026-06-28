"""Rule-based clause classifier (requirements 2, 5).

Classifies a segment into a canonical :class:`ClauseType` using the config-driven
synonyms and patterns, and returns the **evidence and reasoning** behind the
verdict. A heading match outweighs a body match (a clause under a "PENAL INTEREST"
heading is almost certainly penal interest). Below a confidence floor the result is
``UNKNOWN`` — never an unexplained guess.

This is the default :class:`ClauseClassifier`; a future ML/LLM classifier
implements the same interface and is injected without downstream change.
"""

from __future__ import annotations

import re

from .config import load_clause_rules
from .interfaces import ClauseClassifier, ClauseSegment, Classification
from .models import Evidence
from .normalization import normalize_text
from .taxonomy import ClauseType


class RuleBasedClauseClassifier(ClauseClassifier):
    name = "rule_based"

    def __init__(self, *, rules_path: str | None = None, min_confidence: float = 0.45) -> None:
        self._rules = load_clause_rules(rules_path)
        self._min_confidence = min_confidence

    def classify(self, segment: ClauseSegment) -> Classification:
        text_norm = normalize_text(segment.text)
        head_norm = normalize_text(segment.heading)
        if not text_norm and not head_norm:
            return Classification(ClauseType.UNKNOWN, 0.0, [], "Empty segment — nothing to classify.")

        best_type = ClauseType.UNKNOWN
        best_score = 0.0
        best_evidence: list[Evidence] = []
        for rule in self._rules:
            score, evidence = self._score_rule(rule.clause_type, rule, text_norm, head_norm)
            if score > best_score:
                best_score, best_type, best_evidence = score, rule.clause_type, evidence

        if best_type == ClauseType.UNKNOWN or best_score < self._min_confidence:
            reason = (
                f"No clause type reached the confidence floor "
                f"{self._min_confidence:.2f} (best {best_score:.2f}); classified UNKNOWN."
            )
            return Classification(ClauseType.UNKNOWN, round(best_score, 4), best_evidence, reason)

        signals = sorted({e.signal for e in best_evidence})
        shown = "; ".join(f"{e.signal}:'{e.matched_text}'" for e in best_evidence[:4])
        reason = f"Classified {best_type.value} from {len(best_evidence)} signal(s) [{', '.join(signals)}]: {shown}."
        return Classification(best_type, round(min(best_score, 0.99), 4), best_evidence, reason)

    # -- scoring ------------------------------------------------------------- #

    def _score_rule(self, clause_type, rule, text_norm: str, head_norm: str):
        evidence: list[Evidence] = []
        score = 0.0
        signals: set[str] = set()

        for synonym in rule.synonyms:
            pat = rf"\b{re.escape(synonym)}\b"
            if head_norm and re.search(pat, head_norm):
                strength = min(0.99, rule.weight + 0.05)
                score = max(score, strength)
                signals.add("heading")
                evidence.append(Evidence("heading", synonym, "synonym in heading", strength))
            elif re.search(pat, text_norm):
                score = max(score, rule.weight)
                signals.add("synonym")
                evidence.append(Evidence("synonym", synonym, "synonym in body", rule.weight))

        for pattern in rule.patterns:
            head_match = pattern.search(head_norm) if head_norm else None
            if head_match:
                strength = min(0.99, rule.weight + 0.05)
                score = max(score, strength)
                signals.add("heading")
                evidence.append(Evidence("heading", head_match.group(0), pattern.pattern, strength))
            else:
                body_match = pattern.search(text_norm)
                if body_match:
                    strength = rule.weight * 0.98
                    score = max(score, strength)
                    signals.add("pattern")
                    evidence.append(Evidence("pattern", body_match.group(0), pattern.pattern, strength))

        if not evidence:
            return 0.0, []
        if len(signals) >= 2:                        # corroboration across signal kinds
            score = min(0.99, score + 0.04 * (len(signals) - 1))
        return score, evidence
