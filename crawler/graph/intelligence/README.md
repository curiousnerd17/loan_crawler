# Knowledge Graph Intelligence Engine (`crawler/graph/intelligence/`)

Transforms the **structured** outputs of the frozen phases — `ClassificationResult`,
`OcrDocument`, `ClauseDocument`, `FinancialDocument`, `RiskDocument` — into a
deterministic, explainable, serialisable **`GraphDocument`** of typed nodes and
relationships.

> This layer **only builds a graph**. It never parses PDFs, performs OCR, classifies
> documents, extracts clauses, extracts financial values or calculates risk — those
> phases are complete and **frozen**. It consumes their structured intelligence
> through their existing public outputs (duck-typed) and is **purely additive**: no
> frozen module is imported into the strategies or modified.

---

## Architecture

One orchestrator over small, single-responsibility, **injectable** strategies
(requirement 8). The orchestrator is the *only* place that touches the frozen
documents — it distils any subset of the five inputs into the neutral
`SourceDocument`, and every strategy sees only that neutral view.

```
                          KnowledgeGraphEngine                 (engine.py — orchestrator)
       _distill(frozen docs) ─► SourceDocument (neutral view)  (the only upstream coupling)
                                   │ depends only on interfaces.py (DI / Strategy)
   ┌──────────────┬───────────────┼────────────────┬─────────────────────────┐
 GraphBuilder  EntityResolver  RelationshipResolver  GraphValidator        GraphSerializer
 (builder.py)  (resolution.py) (relationships.py)    (validation.py)       (serialization.py)
 nodes +       merge true      mapped + cross-doc     orphans/broken/dup/   JSON / NetworkX /
 structural    duplicates,     edges (versioning,     cycle/provenance/     Neo4j-Cypher /
 edges         flag near-dup   duplicates)            invalid-ref           GraphRAG
```

| File | Responsibility |
|------|----------------|
| `taxonomy.py` | `NodeType` (19 + `Unknown`), `RelationshipType` (19); `SYMMETRIC` / `ACYCLIC` sets. |
| `identifiers.py` | Deterministic, content-addressed IDs + identity normalisation (requirement 1). |
| `models.py` | `Node`, `Relationship`, `Provenance`, `Evidence`, `GraphValidationFinding`, `GraphStatistics`, `GraphDocument` — all `to_dict()`. |
| `config.py` + `data/graph_rules.json` | Cached, file-based node typing + relationship vocabulary + resolution thresholds (requirements 6, 12). |
| `interfaces.py` | The five strategy ABCs + neutral `SourceDocument`/`ClauseView`/`FinancialView`/`RiskView`/`EntityView`. |
| `builder.py` | `DefaultGraphBuilder` — one document → nodes + intrinsic structural edges. |
| `resolution.py` | `DefaultEntityResolver` — merge true duplicates, flag near-duplicates. |
| `relationships.py` | `ConfigRelationshipResolver` — upstream-mapped + cross-document edges. |
| `validation.py` | `DefaultGraphValidator` — structural integrity findings. |
| `serialization.py` | `JsonSerializer`, `NetworkXSerializer` (lazy), `Neo4jSerializer` (Cypher), `GraphRagSerializer`. |
| `engine.py` | Orchestration, duck-typed distillation, edge dedup, statistics, cached default engine. |

---

## Data flow

```
build(classification?, ocr?, clause?, financial?, risk?, reference, version?, …)
  ├─ _distill            : frozen docs → SourceDocument  (structured only; no parsing/OCR/extraction)
  ├─ builder.build       : per document → Nodes + structural edges                    (req 4, 6)
  │                        Document, DocumentVersion, Institution, Product, Clause,
  │                        FinancialField (→ InterestRate/Fee/Charge/Penalty/Repayment),
  │                        Risk, Regulation, named entities;
  │                        issued_by / has_product / has_clause / has_financial /
  │                        has_risk / belongs_to / references / requires / mentions /
  │                        contains / version_of / generated_from
  ├─ resolver.resolve    : merge nodes that share a deterministic id (true dupes);    (req 2, 9)
  │                        flag near-duplicate institutions/products with `duplicates`
  ├─ relationships.resolve: clause/financial/risk `.relationships` → mapped edges;     (req 3, 6, 9)
  │                        cross-doc `supersedes` (versions) + `duplicates` (content hash)
  ├─ _dedup_edges        : collapse identical edges, union evidence
  ├─ validator.validate  : orphan / broken / duplicate-id / illegal-cycle /            (req 10)
  │                        missing-provenance / invalid-reference
  └─ statistics          : node/edge/type counts, merged & orphan counts
        → GraphDocument  (Nodes, Relationships, Provenance, Evidence, Validation,
                          Statistics, Metadata — all JSON-serialisable)

build_documents([...])    : same pipeline over many documents → one cross-linked graph (req 9)
```

## Deterministic IDs (requirement 1)

Every ID is a SHA-1 over the **normalised identity** of the thing it names — never a
counter or UUID. Node IDs live in a stable *scope* namespace decoupled from the
display type (`identifiers.SCOPE_*`), so the builder and the resolver always compute
the same ID for an entity. Consequences:

* the same document always yields an identical graph (byte-for-byte `to_dict()`);
* the same institution / regulation / named entity across documents mints the **same**
  node ID → it collapses to one node (this is what makes cross-document linking and
  exact entity resolution automatic);
* different entities have different normalised identity → different IDs → are never
  conflated.

## Entity resolution (requirement 2)

* **Exact merge** — nodes sharing an ID are the same entity; their provenance, source
  documents and aliases are unioned, the primary's property values win, nothing is
  lost. Institution identity strips corporate suffixes (`Ltd`/`Limited`/`Pvt`/…) and
  applies an optional config alias map so `HDFC Bank Ltd.` and `HDFC Bank` unify.
* **Near-duplicate flagging** — institutions/products with highly similar (but not
  identical) labels are linked with a `duplicates` edge for review and **never
  auto-merged**, so two genuinely different entities can never be silently fused.

## Versioning (requirement 3)

Pass `version=` (and optionally `version_group=` / `supersedes=`). Same `reference`
with different `version` ⇒ one `Document` with multiple `DocumentVersion` nodes
(`version_of`), each `generated_from` its content nodes, chained oldest→newest with
`supersedes` (natural version sort, so `v2` precedes `v10`). Explicit `supersedes`
references and cross-reference version groups are also supported.

## Config-driven (requirement 6)

All graph policy lives in `data/graph_rules.json`, parsed once and memoised
(`load_graph_config`, `lru_cache`):

* `node_types` — default + per-subtype node typing for clauses and financial fields.
* `structural_relationships` — the relationship type of every structural edge.
* `relationship_maps` — how each upstream clause/financial/risk relationship maps to a
  graph edge type (unmapped types are ignored, never guessed).
* `cross_document` — version/duplicate edge types and the duplicate-linking toggle.
* `entity_resolution` — near-duplicate similarity threshold + institution aliases.

There are no hardcoded relationship literals in the traversal code; the structural
traversal is generic and reads its edge types from config.

## Explainability (requirement 4)

Every **node** records `provenance` (which phase, which source document, which upstream
id, the method and a human-readable detail). Every **edge** records `evidence` (kind,
the upstream reference, a description, confidence). The validator flags any node
missing provenance or any edge missing evidence. Nothing is opaque.

## Validation (requirement 10)

`DefaultGraphValidator` returns structured findings for: `duplicate_id`,
`missing_provenance`, `broken_edge`, `invalid_reference` (self-loops on non-symmetric
edges, edges without evidence), `orphan_node`, and `illegal_cycle` (a directed cycle
over the acyclic edge types `version_of`/`supersedes`/`derived_from`/`generated_from`/
`belongs_to`; symmetric edges are excluded). Cycle detection is an iterative DFS, so a
pathological graph cannot exhaust the recursion limit.

## Serialization (requirement 11)

| Format | Call | Notes |
|--------|------|-------|
| JSON | `graph.to_dict()` / `engine.serialize(g, "json")` | Canonical, dependency-free. |
| NetworkX | `engine.serialize(g, "networkx")` | `MultiDiGraph`; **lazy** import — NetworkX is *not* a hard dependency. |
| Neo4j | `engine.serialize(g, "cypher")` | Deterministic `MERGE` script (text); no driver required. |
| GraphRAG | `engine.serialize(g, "graphrag")` | Neutral `{entities, relationships}` doc with descriptions. |

Add a format by implementing `GraphSerializer` and `engine.register_serializer(...)`
— no engine change.

## Thread safety (requirement 5)

No mutable global state. The engine holds only the immutable cached config and
stateless strategies; every `build` uses local state only. `get_default_engine()` is a
double-checked-locked singleton. Safe to share one engine across concurrent workers.

## Never crash (requirement 7)

`build` and `build_documents` never raise: `None`, malformed or partial inputs yield a
degraded `GraphDocument` (empty graph, error in metadata). Each strategy step is run
defensively, so a failure in one document or one strategy does not abort the build.

## Performance (requirement 12)

Config is parsed once and shared (`lru_cache`). Each document is built exactly once;
nodes are deduped by deterministic ID (no duplicate construction); edges are deduped
by ID with evidence unioned. Validation is `O(V+E)`. The structures are plain
dataclasses with on-demand indices.

---

## Extension points

| To customise… | Implement | Inject via |
|---------------|-----------|------------|
| how nodes/structural edges are built | `GraphBuilder` | `KnowledgeGraphEngine(builder=…)` |
| how duplicates are resolved | `EntityResolver` | `KnowledgeGraphEngine(resolver=…)` |
| inter-entity / cross-doc edges | `RelationshipResolver` | `KnowledgeGraphEngine(relationship_resolver=…)` |
| structural validation | `GraphValidator` | `KnowledgeGraphEngine(validator=…)` |
| an export format | `GraphSerializer` | `engine.register_serializer(…)` |

Graph policy that is *data* (node typing, relationship vocabulary, thresholds,
aliases) is edited in `data/graph_rules.json` with no code change.

## Limitations

* **Recall is bounded by upstream.** The graph reflects exactly what the frozen
  phases produced; it adds no new extraction.
* **`Person` / `Address` / `Date` / `Reference` nodes** are populated only from
  *structured* signals — the optional `entities=` channel (for a future NER phase) and
  OCR-metadata dates. This layer performs no NER and never invents names.
* **Near-duplicate flagging** is lexical (label similarity), tuned by
  `entity_resolution.institution_duplicate_similarity`; it flags, never merges.
* **Cross-document duplicate detection** relies on a supplied/derived `content_hash`
  (OCR metadata, or a fingerprint of already-extracted OCR text).
* **Versioning** uses the `reference` / `version` / `version_group` / `supersedes`
  you provide; it does not infer version lineage from content.

## Future GraphRAG integration

The `graphrag` serializer already emits a neutral `{entities, relationships}` document
(ids, types, names, natural-language descriptions, weights) — the shape a GraphRAG
retriever ingests. The later **Semantic Search / Embeddings / Vector / GraphRAG / LLM**
phases can build on this without changing the engine: embed each entity/relationship
`description`, attach vectors as node/edge properties (a custom `GraphSerializer` or a
post-processing pass), and traverse with the existing typed edges. Because IDs are
deterministic, embeddings and graph stay aligned across rebuilds. **None of that is
built here** — Knowledge Graph is the sole objective of this phase.

## Usage

```python
from crawler.graph.intelligence import KnowledgeGraphEngine

engine = KnowledgeGraphEngine()
graph = engine.build(
    classification=classification_result,   # ClassificationResult (optional)
    ocr=ocr_document,                        # OcrDocument (optional)
    clause=clause_document,                  # ClauseDocument (optional)
    financial=financial_document,            # FinancialDocument (optional)
    risk=risk_document,                      # RiskDocument (optional)
    reference="kfs.pdf",
    version="v2", supersedes="kfs_v1.pdf",   # versioning (optional)
)

graph.nodes, graph.relationships           # typed, explainable
graph.statistics.node_type_counts          # counts by type
graph.validations                          # structural findings
payload = graph.to_dict()                  # JSON-serialisable

engine.serialize(graph, "cypher")           # Neo4j MERGE script
engine.serialize(graph, "graphrag")         # GraphRAG-ready document

# Cross-document graph (shared institutions / regulations link automatically):
bundle = engine.build_documents([
    {"clause": kfs_clause, "financial": kfs_fin, "reference": "kfs.pdf"},
    {"clause": mitc_clause, "financial": mitc_fin, "reference": "mitc.pdf"},
])
```

## Integration

Additive. The engine is exposed for the *next* phases (Semantic Search / GraphRAG /
LLM reasoning) to consume. The frozen Discovery, Downloader, Classification, OCR,
Clause, Financial and Risk layers are untouched.
