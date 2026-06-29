# Risk Intelligence Engine (`crawler/risk/intelligence/`)

Transforms the **structured** outputs of Clause Intelligence (`ClauseDocument`) and
Financial Intelligence (`FinancialDocument`) into **explainable borrower risk**. It
consumes only structured intelligence — it never parses OCR or raw PDFs and never
re-runs extraction (requirement 1).

> A **new package alongside the frozen legacy** `crawler.risk.engine` (`assess_risk`,
> `CLAUSE_RISK_MAPPING`), which feeds the existing pipeline and is left untouched.

---

## Architecture

One orchestrator over small, single-responsibility, **injectable** collaborators
(no god class); the orchestrator depends only on the `interfaces.py` abstractions.

```
                         RiskIntelligenceEngine             (engine.py — orchestrator)
                                   │ depends only on interfaces (DI / Strategy)
   ┌───────────────┬───────────────┼───────────────┬──────────────────────────────┐
RiskAnalyzer    RiskAggregator   RiskValidator    build_summary           (cross-doc compare)
(analyzer.py)   (aggregator.py)  (validation.py)  (summary.py)            engine.compare()
 rules → risks   score + level    impossible/      top risks / why /       missing / conflicting /
 + evidence      (config weights) duplicate/…      attention / missing     contradictory / inconsistency
```

| File | Responsibility |
|------|----------------|
| `taxonomy.py` | `RiskType` (19 + `UNKNOWN`), `RiskLevel` (safe…critical), `RiskRelationshipType`. |
| `models.py` | `Risk`, `RiskEvidence`, `RiskRelationship`, `RiskValidationFinding`, `RiskSummary`, `RiskDocument`, `RiskComparison` — all `to_dict()`. |
| `config.py` + `data/risk_rules.json`, `data/risk_weights.json` | Cached, file-based rules + weights/thresholds. |
| `interfaces.py` | `RiskAnalyzer` / `RiskAggregator` / `RiskValidator` ABCs + neutral `RiskInput`/`ClauseRef`/`FinancialRef`. |
| `analyzer.py` | `RuleBasedRiskAnalyzer` — evaluates config rules, builds explainable risks. |
| `aggregator.py` | `WeightedRiskAggregator` — overall score + level (configurable). |
| `validation.py` | `DefaultRiskValidator` — impossible/inconsistent situations. |
| `summary.py` | `build_summary` — plain-language borrower summary. |
| `engine.py` | Orchestration, structured-input building, cross-document comparison. |

---

## Flow

```
analyze(clause_document, financial_document)
  ├─ RiskInput            : distil clauses + financials + missing + contradictions + validations
  │                         (structured only — no OCR, no re-extraction)
  ├─ analyzer.analyze     : config rules → explainable risks (evidence + reasoning)   (req 2,4,5)
  ├─ link relationships   : derived_from / related_to                                  (req 3)
  ├─ aggregator.aggregate : overall score + risk level                                 (req 6)
  ├─ validator.validate   : negative amount / impossible % / duplicate / missing …     (req 9)
  └─ build_summary        : top risks, why, attention, disclosures, plain explanation  (req 8)
        → RiskDocument

compare([kfs, mitc, …])   : missing disclosures + conflicting financials +
                            contradictory clauses + overall inconsistency              (req 7)
```

## Rule engine + scoring

Rules live in `risk_rules.json`. A rule fires when **all** of its `when` groups hold
(`clause_any`/`financial_present`/`validation_any` = OR; `financial` comparisons =
AND); the engine keeps the **highest-severity** rule per risk type and merges
evidence. Aggregation (`risk_weights.json`):
`score = Σ severity_points × category_weight × rule_weight × confidence`, capped at
`max_score`; the level is the highest threshold met, and any `critical` risk floors
the level at `critical_floor`. **No ML, no opaque score** — every number traces to
config + matched evidence.

## Extension points (requirement 10)

Implement `RiskAnalyzer`, `RiskAggregator` or `RiskValidator` and inject it —
`RiskIntelligenceEngine(analyzer=MyMLAnalyzer())`. Nothing downstream changes. Rules,
weights and thresholds are data (`data/*.json`), cached via `lru_cache`.

## Explainability (requirement 4)

Every `Risk` carries `severity`, `confidence`, `explanation`, `reasoning`,
`matched_clauses`, `matched_financials` and a list of `RiskEvidence` (clause /
financial / missing / contradiction / validation). The borrower summary is a
presentation of these — it introduces no new scoring.

## Never crash (requirement 11)

`analyze` and `compare` never raise: `None`, malformed, or empty inputs yield a
degraded `RiskDocument` (level `safe`, error in metadata).

## Known limitations

* **Rule-based** by design (no ML): risks outside the configured rules are not
  detected — extend `risk_rules.json` or inject a custom analyzer.
* **Thresholds are heuristics** (e.g. interest ≥ 18% p.a. = high) tuned for Indian
  retail loans; tune in `risk_weights.json` / `risk_rules.json`.
* **Cross-document comparison** compares the best non-derived value per field type
  and surfaces each document's missing/contradiction counts; it does not attempt
  semantic clause-by-clause diffing (that is the Knowledge Graph's job).
* Consumes whatever the Clause/Financial engines produce — recall is bounded by
  those upstream engines (documented in their READMEs).

## Usage

```python
from crawler.risk.intelligence import RiskIntelligenceEngine
engine = RiskIntelligenceEngine()
risk = engine.analyze(clause_document, financial_document, document_type="KFS")
risk.risk_level            # RiskLevel.safe … critical
risk.risks                 # list[Risk] — explained, with evidence
risk.summary               # borrower-facing RiskSummary
payload = risk.to_dict()   # JSON-serialisable
comparison = engine.compare([kfs_risk, mitc_risk])   # cross-document
```

## Integration

Additive: the engine is exposed for the next phase (Knowledge Graph / Borrower
Explanation) to consume. The frozen pipeline, OCR, Clause, Financial, Classification
and Discovery layers and the legacy `assess_risk` are untouched.
