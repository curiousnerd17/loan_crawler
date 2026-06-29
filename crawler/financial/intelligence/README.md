# Financial Intelligence Engine (`crawler/financial/intelligence/`)

Extracts, normalizes, validates and **explains** every financial value in a loan
document, producing structured facts for downstream Risk / Knowledge-Graph /
Borrower-Explanation consumers. It is *not* a regex extractor — correctness and
explainability are first-class.

> A **new package alongside the frozen** `crawler.financial.engine`
> (`FinancialExtractor`) and `crawler.financial.detectors`, which feed the existing
> pipeline and are left untouched. The new engine consumes the **frozen Clause
> Intelligence output** (`ClauseDocument` → `Clause`) by duck-typing — the clause is
> the primary source; raw OCR is never re-parsed (requirement 5).

---

## Architecture

One orchestrator over small, single-responsibility, **injectable** collaborators
(no god class); the orchestrator depends only on `interfaces.py` abstractions.

```
                       FinancialIntelligenceEngine          (engine.py — orchestrator)
                                  │ depends only on interfaces (DI / Strategy)
        ┌────────────────────────┼───────────────────────┬──────────────────────┐
   FieldExtractor            DerivedCalculator        FinancialValidator     (cross-doc compare)
   (extractor.py)            (calculator.py)          (validation.py)        engine.compare()
   clause → fields           EAR / totals / fee%      impossible % /          inconsistencies +
   label-anchored +          marked derived (req 9)   conflicts / units        missing disclosures
   ValueNormalizer (req 2)                            (req 8)                  (req 6)
```

| File | Responsibility |
|------|----------------|
| `taxonomy.py` | `FinancialFieldType` (29 + `UNKNOWN`), `ValueKind`, `Currency`, `RateBasis`, `FinancialRelationshipType`. |
| `models.py` | Output model: `FinancialField`, `FinancialEvidence`, `FinancialRelationship`, `ValidationFinding`, `FinancialDocument`, `FinancialComparison` — all `to_dict()`. |
| `normalization.py` | `ValueNormalizer` — currency/lakh/crore/number-words, %, bps, fractions, per-month↔annum. |
| `config.py` + `data/financial_rules.json` | Cached, file-based field rules (labels, value kinds, clause hints). |
| `interfaces.py` | `FieldExtractor` / `Calculator` / `Validator` ABCs + neutral `ClauseView`. |
| `extractor.py` | `RuleBasedFieldExtractor` — label-anchored, explainable, UNKNOWN fallback. |
| `calculator.py` | `DerivedCalculator` — annualized rate, EAR, total payable, total interest, fee %. |
| `validation.py` | `FinancialValidator` — impossible %, currency, duplicates, units, conflicts. |
| `engine.py` | Orchestration, clause integration, cross-document comparison. |

---

## Extraction pipeline

```
analyze(clause_document)            # frozen Clause Intelligence output
  ├─ ClauseView per clause          # normalized clause text = primary source (req 5)
  ├─ extract                        # label-anchored values, normalized + explained (req 1–4)
  ├─ derive                         # EAR, total payable, fee % … marked derived (req 9)
  ├─ validate                       # impossible % / conflicts / units / duplicates (req 8)
  └─ link conflicts                 # conflicts_with relationships (req 7)
        → FinancialDocument

compare([kfs, mitc, …])             # inconsistent rates/fees + missing disclosures (req 6)
```

Extraction is **label-anchored**: a field is read only where its label matches (so
"floating rate" never captures a plain "interest rate" value), the value is parsed
from the window around the label, and the clause a value is *primarily about*
(e.g. an `INTEREST` clause → `INTEREST_RATE`) is read even without a label.

## Normalization strategy (requirement 2)

`ValueNormalizer` returns canonical numbers with unit/currency/basis:
`₹10 lakh → 1_000_000 (INR)`, `Rs. 1,00,000 → 100000`, `ten lakh → 1_000_000`,
`$1,200 → 1200 (USD)`, `50 bps → 0.5%`, `1/2% → 0.5%`, `2% per month → 2.0` with the
**annual equivalent retained separately** (`annualized = 24.0`).

## Calculation engine (requirement 9)

Deterministic only — every output is `derived=True` with a `calculated_from`
relationship and a formula in `reasoning`: annualized rate (per-month × 12),
effective annual rate (monthly compounding), total payable (EMI × count), total
interest (payable − principal), and fee/charge percentage (amount ÷ loan amount).

## Validation rules (requirement 8)

Impossible percentages (a rate outside 0–100%), unspecified currency, duplicate
values, inconsistent units for one field type, and conflicting disclosures (same
field, different value) — compared on an **annualized** basis so 2%/month and
24%/annum are not a false conflict. Findings are structured (`severity`, `kind`,
`field_ids`, `detail`), never exceptions.

## Explainability (requirement 4)

Every field carries `confidence`, `evidence` (the rule/label that fired + matched
text + source text) and a `reasoning` string. Derived values state their formula.
There are no unexplained values.

## Extension points (requirement 11)

Implement `FieldExtractor` (e.g. an LLM extractor), `Calculator` or `Validator` and
inject it: `FinancialIntelligenceEngine(extractor=MyLLM())`. Nothing downstream
changes. Field rules are data (`financial_rules.json`), cached via `lru_cache`.

## Performance (requirement 12)

Config parsed once and cached; collaborators are stateless; each document is
processed independently with bounded memory; the default engine is cached
process-wide and thread-safe.

## Known limitations

* **Rule/label-based** recall: a value with no recognized label and an unmatched
  clause type becomes `UNKNOWN` (by design — see the extractor extension point).
* **Currency assumed local** when no symbol is present (flagged as a warning).
* **Derived calculations** assume monthly compounding for EAR and simple EMI×count
  for total payable; amortization schedules are out of scope for this phase.
* **English-only** labels/number-words; multilingual values fall to `UNKNOWN` until
  localized rules are added to `financial_rules.json`.
* **Tables** are consumed as the table-row clauses the Clause engine already emits;
  column-aware financial table parsing is left to a future extractor.

## Usage

```python
from crawler.financial.intelligence import FinancialIntelligenceEngine
engine = FinancialIntelligenceEngine()
fin = engine.analyze(clause_document, document_type="KFS")   # FinancialDocument
fin.fields            # list[FinancialField] — typed, normalized, explained
fin.validations       # list[ValidationFinding]
payload = fin.to_dict()                                       # JSON-serialisable
comparison = engine.compare([kfs_fin, mitc_fin])             # cross-document
```

## Integration

Additive: the engine is exposed for the next phases (Risk / Knowledge Graph /
Borrower Explanation) to consume. The frozen pipeline, OCR, Clause, Classification
and Discovery layers and the legacy `FinancialExtractor` are untouched.
