# Clause Intelligence Engine (`crawler/clauses/intelligence/`)

Understands loan-document **clauses** — it segments, classifies, normalizes,
explains and validates them, producing structured output for the downstream
Financial / Risk / Knowledge-Graph / Borrower-Explanation consumers. It is *not* a
keyword detector: explainability and structure come first.

> This is a **new package alongside the frozen** `crawler.clauses.engine`
> (`extract_clauses`) and `crawler.clauses.detectors`, which feed the risk engine
> and are left untouched. The new engine consumes the **frozen OCR output model**
> (`OcrDocument`) by duck-typing, so it adds no coupling to OCR internals.

---

## Architecture

One orchestrator over small, single-responsibility, **injectable** collaborators
(no god class); the orchestrator depends only on the `interfaces.py` abstractions.

```
                         ClauseIntelligenceEngine            (engine.py — orchestrator)
                                    │ depends only on interfaces (DI / Strategy)
   ┌──────────────┬────────────────┼───────────────┬───────────────┬──────────────┐
ClauseSegmenter  ClauseClassifier  ValueExtractor  DuplicateMerger  Relationship/   RbiMapper
(segmentation)   (classifier)      (analysis)      (analysis)       Contradiction    (analysis)
 numbered/nested  synonyms+patterns  %, ₹, days     merge across     detectors        config-driven
 headings/bullets explainable        per type       pages (req 8)    (req 7, 10)      missing (req 6,9)
```

| File | Responsibility |
|------|----------------|
| `taxonomy.py` | `ClauseType` (27 canonical types + `UNKNOWN`) and `RelationshipType`. |
| `models.py` | Output model: `Clause`, `Evidence`, `ClauseRelationship`, `MissingClause`, `Contradiction`, `ClauseDocument`, `ClauseComparison` — all `to_dict()`. |
| `interfaces.py` | `ClauseSegmenter` / `ClauseClassifier` ABCs + `SourceLine`, `ClauseSegment`, `Classification`. |
| `segmentation.py` | `StructuralSegmenter` — numbered/nested/bullet/heading/annexure/schedule/multi-page splitting. |
| `normalization.py` | `normalize_text` + `ClauseNormalizer` (synonym → canonical). |
| `classifier.py` | `RuleBasedClauseClassifier` — config-driven, explainable. |
| `analysis.py` | `ValueExtractor`, `DuplicateMerger`, `ContradictionDetector`, `RelationshipDetector`, `RbiMapper`. |
| `config.py` + `data/*.json` | Cached, file-based config (clause rules + RBI policy). |
| `engine.py` | Orchestration, OCR integration, multi-document comparison. |

---

## Clause pipeline

```
analyze(ocr_document)  ── or ──  analyze_text(text)
  ├─ lines           : reading-ordered body lines (header/footer/page-number skipped)
  ├─ segment         : lines → logical clauses (numbered, nested, headings, bullets, multi-page)
  ├─ classify        : each segment → ClauseType + confidence + evidence + reasoning
  ├─ extract values  : %, ₹, days, months (for contradictions)
  ├─ merge duplicates: same clause across pages → one clause, all pages kept   (req 8)
  ├─ relationships   : depends_on / overrides / extends / references           (req 7)
  ├─ RBI annotate    : attach RBI references; compute missing mandatory        (req 6, 9)
  └─ contradictions  : conflicting values within the document → both clauses   (req 10)
        → ClauseDocument

compare([kfs, mitc, …]) → ClauseComparison   (inconsistencies + missing disclosures, req 11)
```

All coordinates of meaning are **canonical**: downstream reads `ClauseType`, never raw text.

---

## Extension points (Strategy / DI)

* **New classifier** (e.g. an LLM): implement `ClauseClassifier.classify(segment) ->
  Classification` and inject it — `ClauseIntelligenceEngine(classifier=MyLLM())`.
  Nothing downstream changes (requirement 13).
* **New segmenter**: implement `ClauseSegmenter` and inject.
* **Analyzers** (`ValueExtractor`, `DuplicateMerger`, `ContradictionDetector`,
  `RelationshipDetector`, `RbiMapper`) are all injectable too.

---

## Normalization strategy (requirement 3)

Each canonical clause type owns a list of **synonyms** and **patterns** in
`data/clause_rules.json`. `normalize_text` de-hyphenates across line/page breaks,
lowercases and collapses whitespace; `ClauseNormalizer` maps a phrase to its
canonical type by longest-synonym-first matching. So "late payment fee", "delay
charges" and "penal charges" all resolve to `PENAL_INTEREST`. A heading match
outweighs a body match.

## RBI mapping strategy (requirement 6)

The RBI policy lives in `data/rbi_rules.json` — **not hardcoded** — keyed by the
frozen Classification engine's document types (`KFS`, `MITC`, `LOAN_AGREEMENT`,
`SANCTION_LETTER`). `RbiMapper` attaches a human-readable reference to each clause
and reports any mandatory clause absent from the document as a structured
`MissingClause`. Editing policy means editing JSON, not code.

## Explainability (requirement 5)

Every clause carries `confidence`, a list of `Evidence` (signal kind — heading /
synonym / pattern — the matched text, the rule that fired, and its score) and a
human-readable `reasoning` string. `UNKNOWN` results explain *why* nothing reached
the confidence floor. There are no unexplained classifications.

---

## Performance (requirement 14)

* Config (compiled regex rules + RBI policy) is parsed once via `lru_cache` and
  reused across thousands of documents.
* Each document is processed independently with bounded memory; the default engine
  is cached process-wide (`get_default_engine()`, thread-safe).
* Collaborators are stateless, so one engine instance is safe to reuse concurrently.

## Error handling (requirement 15)

`analyze` / `analyze_text` / `compare` never raise: malformed/`None`/empty input,
incomplete pages, missing headings and multilingual text all degrade to a
well-formed (possibly empty) result. Per-segment classification is isolated so one
bad segment can't sink the document.

---

## Known limitations

* **Rule-based classification** — strong, explainable recall on Indian-English loan
  wording, but genuinely novel phrasings fall to `UNKNOWN` (by design — see the
  classifier extension point for an LLM plug-in).
* **Multilingual** — segmentation and structure are language-agnostic, but the
  shipped synonyms/patterns are English; Hindi/regional clauses classify as
  `UNKNOWN` until localized synonyms are added to `clause_rules.json`.
* **Contradiction detection** is value-based (%, ₹, days, months); purely textual
  contradictions ("allowed" vs "not allowed") are out of scope for this phase.
* **Heading detection** is heuristic (case/length/punctuation); unusually formatted
  headings may be read as body. Segmentation is deliberately conservative to avoid
  splitting clauses incorrectly.
* **Relationship detection** resolves explicit cross-references ("subject to clause
  3.2"); implicit semantic dependencies are left to the Knowledge Graph phase.

---

## Usage

```python
from crawler.clauses.intelligence import ClauseIntelligenceEngine
engine = ClauseIntelligenceEngine()

# From the frozen OCR output model:
doc = engine.analyze(ocr_document, document_type="KFS")     # ClauseDocument
doc.clauses            # list[Clause] — typed, normalized, explained
doc.missing_mandatory  # list[MissingClause]
doc.contradictions     # list[Contradiction]
payload = doc.to_dict()  # fully JSON-serialisable

# Multi-document consistency:
comparison = engine.compare([kfs_doc, mitc_doc])            # ClauseComparison
```

## Integration

This phase is additive: the engine is exposed for the next phases (Financial /
Risk / Knowledge Graph) to consume. The frozen pipeline, OCR, Classification,
Discovery and the legacy `extract_clauses` are untouched.
