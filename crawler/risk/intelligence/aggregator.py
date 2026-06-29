"""Risk aggregation (requirement 6).

Combines individual risks into an overall score (0–max) and a level
(safe/low/medium/high/critical). Scoring is transparent and fully configurable via
``risk_weights.json``: score = Σ severity_points × category_weight × rule_weight ×
confidence, capped at ``max_score``; the level is the highest threshold met, and any
``critical`` risk floors the level at ``critical_floor``.
"""

from __future__ import annotations

from .config import load_risk_weights
from .interfaces import RiskAggregator
from .models import Risk
from .taxonomy import RiskLevel


class WeightedRiskAggregator(RiskAggregator):
    def __init__(self, *, weights_path: str | None = None) -> None:
        self._weights_path = weights_path

    def aggregate(self, risks: list[Risk]) -> tuple[float, RiskLevel]:
        weights = load_risk_weights(self._weights_path)
        score = 0.0
        for risk in risks:
            score += (
                weights.points(risk.severity)
                * weights.category_weight(risk.risk_type)
                * float(risk.weight or 1.0)
                * float(risk.confidence or 0.0)
            )
        score = round(min(weights.max_score, score), 2)
        level = weights.level_for(score)
        # A critical individual risk floors the overall level.
        if any(r.severity == RiskLevel.CRITICAL for r in risks) and level.rank < weights.critical_floor.rank:
            level = weights.critical_floor
        return score, level
