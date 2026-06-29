"""Comprehensive tests for the Knowledge Graph Intelligence Engine (requirement 14).

Covers deterministic IDs, entity resolution, relationship creation, serialization
(JSON / NetworkX / Neo4j-Cypher / GraphRAG), validation, versioning, thread safety,
cross-document linking, malformed inputs, duplicate detection, stress, regression
(determinism), explainability, config-driven typing, strategy pluggability,
never-crash behaviour, and integration with the real frozen Clause/Financial/Risk
engines.
"""

from __future__ import annotations

import concurrent.futures
import json
from types import SimpleNamespace as NS

import pytest

from crawler.graph.intelligence import (
    ConfigRelationshipResolver,
    DefaultEntityResolver,
    DefaultGraphBuilder,
    DefaultGraphValidator,
    EntityView,
    Evidence,
    GraphBuilder,
    GraphDocument,
    KnowledgeGraphEngine,
    NodeType,
    Provenance,
    RelationshipType,
    SourceDocument,
    get_default_engine,
    load_graph_config,
    new_node,
    new_relationship,
    to_cypher,
    to_graphrag,
    to_networkx,
)
from crawler.graph.intelligence.identifiers import (
    document_node_id,
    institution_node_id,
    version_node_id,
)

ENGINE = KnowledgeGraphEngine()


# --------------------------------------------------------------------------- #
# Duck-typed stub builders mirroring the frozen documents
# --------------------------------------------------------------------------- #


def crel(rtype, target, reason=""):
    return NS(type=NS(value=rtype), target_clause_id=target, reason=reason)


def clause(cid, ctype, conf=0.9, page=1, heading=None, rbi=(), rels=(), values=None):
    return NS(clause_id=cid, clause_type=NS(value=ctype), confidence=conf, source_page=page,
              heading=heading if heading is not None else ctype.title(), original_text=ctype,
              normalized_text=ctype, rbi_references=list(rbi), relationships=list(rels),
              extracted_values=dict(values or {}))


def cdoc(clauses=(), missing=(), doctype="KFS", ref="kfs.pdf", contradictions=()):
    return NS(document_reference=ref, document_type=doctype, language="en", clauses=list(clauses),
              missing_mandatory=[NS(clause_type=NS(value=m)) for m in missing],
              contradictions=list(contradictions))


def frel(rtype, target, reason=""):
    return NS(type=NS(value=rtype), target_field_id=target, reason=reason)


def field(fid, ftype, val=None, sc="", conf=0.9, derived=False, rels=()):
    return NS(field_id=fid, field_type=NS(value=ftype), normalized_value=val, annualized_value=val,
              unit="%", currency=NS(value="INR"), source_clause=sc, confidence=conf,
              derived=derived, relationships=list(rels))


def fdoc(fields=(), ref="kfs.pdf", doctype="KFS"):
    return NS(document_reference=ref, document_type=doctype, fields=list(fields), validations=[])


def rrel(rtype, target, reason=""):
    return NS(type=NS(value=rtype), target_risk_id=target, reason=reason)


def risk(rid, rtype, sev="high", mc=(), mf=(), rels=()):
    return NS(risk_id=rid, risk_type=NS(value=rtype), severity=NS(value=sev), confidence=0.8,
              explanation=rtype, matched_clauses=list(mc), matched_financials=list(mf),
              relationships=list(rels))


def rdoc(risks=(), ref="kfs.pdf", doctype="KFS"):
    return NS(document_reference=ref, document_type=doctype, risks=list(risks))


def clf(doctype="KFS", inst="HDFC Bank", prod="Personal Loan", dc=0.95, ic=0.9, pc=0.8):
    return NS(document_type=NS(label=doctype, confidence=dc),
              institution=NS(label=inst, confidence=ic), product=NS(label=prod, confidence=pc))


def rich_graph(ref="kfs.pdf"):
    """A full single-document graph used by several tests."""
    return ENGINE.build(
        classification=clf(),
        clause=cdoc([
            clause("seg-1", "INTEREST", rbi=["RBI Master Direction 2022"]),
            clause("seg-2", "PENAL_INTEREST",
                   rels=[crel("depends_on", "seg-1", "penalty applies on interest")]),
            clause("seg-3", "COLLATERAL"),
        ], missing=["EMI"], ref=ref),
        financial=fdoc([
            field("f1", "INTEREST_RATE", 24.0, "seg-1"),
            field("f2", "PROCESSING_FEE", 10000.0, "seg-1"),
            field("f3", "EMI_AMOUNT", 5000.0, "seg-1"),
        ], ref=ref),
        risk=rdoc([risk("risk:HIGH_INTEREST", "HIGH_INTEREST", mc=["seg-1"], mf=["f1"])], ref=ref),
        reference=ref,
    )


def types_of(graph):
    return {n.type for n in graph.nodes}


def rel_types_of(graph):
    return {r.type for r in graph.relationships}


# --------------------------------------------------------------------------- #
# 1. Deterministic IDs
# --------------------------------------------------------------------------- #


class TestDeterministicIds:
    def test_identical_builds_identical_ids(self):
        a, b = rich_graph(), rich_graph()
        assert [n.id for n in a.nodes] == [n.id for n in b.nodes]
        assert [r.id for r in a.relationships] == [r.id for r in b.relationships]

    def test_to_dict_byte_identical(self):
        a = json.dumps(rich_graph().to_dict(), sort_keys=True)
        b = json.dumps(rich_graph().to_dict(), sort_keys=True)
        assert a == b

    def test_ids_are_content_addressed(self):
        g = rich_graph()
        assert g.node_by_id(document_node_id("kfs.pdf")) is not None
        assert g.node_by_id(institution_node_id("hdfc bank")) is not None

    def test_different_reference_different_document_node(self):
        assert document_node_id("a.pdf") != document_node_id("b.pdf")


# --------------------------------------------------------------------------- #
# 2 + 9. Entity resolution + cross-document linking
# --------------------------------------------------------------------------- #


class TestEntityResolution:
    def test_same_institution_merges_across_documents(self):
        g = ENGINE.build_documents([
            {"classification": clf(inst="HDFC Bank"), "clause": cdoc([clause("c", "INTEREST")], ref="a.pdf"), "reference": "a.pdf"},
            {"classification": clf(inst="HDFC Bank"), "clause": cdoc([clause("c", "INTEREST")], ref="b.pdf"), "reference": "b.pdf"},
        ])
        institutions = g.nodes_of(NodeType.INSTITUTION)
        assert len(institutions) == 1
        assert set(institutions[0].source_documents) == {"a.pdf", "b.pdf"}
        assert g.statistics.merged_node_count >= 1

    def test_institution_suffix_normalisation_merges(self):
        g = ENGINE.build_documents([
            {"classification": clf(inst="HDFC Bank Ltd."), "reference": "a.pdf"},
            {"classification": clf(inst="HDFC Bank"), "reference": "b.pdf"},
        ])
        assert len(g.nodes_of(NodeType.INSTITUTION)) == 1

    def test_different_institutions_never_merge(self):
        g = ENGINE.build_documents([
            {"classification": clf(inst="HDFC Bank"), "reference": "a.pdf"},
            {"classification": clf(inst="ICICI Bank"), "reference": "b.pdf"},
        ])
        assert len(g.nodes_of(NodeType.INSTITUTION)) == 2

    def test_near_duplicate_flagged_not_merged(self):
        g = ENGINE.build_documents([
            {"classification": clf(inst="State Bank of India"), "reference": "a.pdf"},
            {"classification": clf(inst="State Bank of Indea"), "reference": "b.pdf"},
        ])
        assert len(g.nodes_of(NodeType.INSTITUTION)) == 2          # never merged
        assert RelationshipType.DUPLICATES in rel_types_of(g)       # but flagged

    def test_shared_regulation_links_documents(self):
        g = ENGINE.build_documents([
            {"clause": cdoc([clause("c", "INTEREST", rbi=["RBI Circular 99"])], ref="a.pdf"), "reference": "a.pdf"},
            {"clause": cdoc([clause("c", "INTEREST", rbi=["RBI Circular 99"])], ref="b.pdf"), "reference": "b.pdf"},
        ])
        regs = g.nodes_of(NodeType.REGULATION)
        assert len(regs) == 1
        assert set(regs[0].source_documents) == {"a.pdf", "b.pdf"}


# --------------------------------------------------------------------------- #
# Relationship creation (structural + config-mapped)
# --------------------------------------------------------------------------- #


class TestRelationshipCreation:
    def test_structural_edges_present(self):
        g = rich_graph()
        present = rel_types_of(g)
        for rt in (RelationshipType.ISSUED_BY, RelationshipType.HAS_PRODUCT, RelationshipType.HAS_CLAUSE,
                   RelationshipType.HAS_FINANCIAL, RelationshipType.HAS_RISK, RelationshipType.BELONGS_TO,
                   RelationshipType.REFERENCES, RelationshipType.REQUIRES, RelationshipType.DERIVED_FROM):
            assert rt in present, rt

    def test_mapped_clause_relationship(self):
        g = rich_graph()
        assert RelationshipType.DEPENDS_ON in rel_types_of(g)

    def test_mapped_financial_relationship(self):
        g = ENGINE.build(financial=fdoc([
            field("f1", "INTEREST_RATE", 12.0),
            field("f2", "EFFECTIVE_INTEREST_RATE", 13.0, rels=[frel("derived_from", "f1")]),
        ]), reference="k")
        derived = [r for r in g.relationships if r.type == RelationshipType.DERIVED_FROM]
        assert any(r.source_id.startswith("financial:") for r in derived)

    def test_mapped_risk_relationship(self):
        g = ENGINE.build(risk=rdoc([
            risk("risk:A", "FLOATING_RATE"),
            risk("risk:B", "VARIABLE_EMI", rels=[rrel("related_to", "risk:A")]),
        ]), reference="k")
        assert RelationshipType.RELATED_TO in rel_types_of(g)

    def test_unmapped_relationship_ignored(self):
        # An upstream relationship type with no config mapping must not create an edge.
        g = ENGINE.build(clause=cdoc([
            clause("c1", "INTEREST"),
            clause("c2", "CHARGES", rels=[crel("totally_unknown_rel", "c1")]),
        ]), reference="k")
        assert all(r.type != RelationshipType.RELATED_TO or "c2" not in r.source_id for r in g.relationships)

    def test_every_edge_endpoints_exist(self):
        g = rich_graph()
        ids = {n.id for n in g.nodes}
        for r in g.relationships:
            assert r.source_id in ids and r.target_id in ids


# --------------------------------------------------------------------------- #
# Config-driven node typing (requirement 6)
# --------------------------------------------------------------------------- #


class TestConfigDrivenTyping:
    @pytest.mark.parametrize("ftype,expected", [
        ("INTEREST_RATE", NodeType.INTEREST_RATE),
        ("PENAL_INTEREST", NodeType.PENALTY),
        ("PROCESSING_FEE", NodeType.FEE),
        ("FORECLOSURE_CHARGES", NodeType.CHARGE),
        ("EMI_AMOUNT", NodeType.REPAYMENT),
        ("LOAN_AMOUNT", NodeType.FINANCIAL_FIELD),
    ])
    def test_financial_node_specialisation(self, ftype, expected):
        g = ENGINE.build(financial=fdoc([field("f1", ftype, 1.0)]), reference="k")
        assert expected in types_of(g)

    def test_collateral_clause_specialisation(self):
        g = ENGINE.build(clause=cdoc([clause("c1", "COLLATERAL")]), reference="k")
        assert NodeType.COLLATERAL in types_of(g)

    def test_config_cached(self):
        assert load_graph_config() is load_graph_config()


# --------------------------------------------------------------------------- #
# 4. Explainability — provenance on every node, evidence on every edge
# --------------------------------------------------------------------------- #


class TestExplainability:
    def test_every_node_has_provenance(self):
        g = rich_graph()
        assert g.nodes
        assert all(n.provenance for n in g.nodes)

    def test_every_edge_has_evidence(self):
        g = rich_graph()
        assert g.relationships
        assert all(r.evidence for r in g.relationships)


# --------------------------------------------------------------------------- #
# 11. Serialization
# --------------------------------------------------------------------------- #


class TestSerialization:
    def test_json_serializable(self):
        payload = json.dumps(rich_graph().to_dict())
        for key in ('"nodes"', '"relationships"', '"validations"', '"statistics"', '"metadata"', '"schema_version"'):
            assert key in payload

    def test_statistics_match_collections(self):
        g = rich_graph()
        assert g.statistics.node_count == len(g.nodes)
        assert g.statistics.relationship_count == len(g.relationships)

    def test_networkx_export(self):
        g = rich_graph()
        nxg = to_networkx(g)
        assert nxg.number_of_nodes() == len(g.nodes)
        assert nxg.number_of_edges() == len(g.relationships)

    def test_cypher_export_deterministic(self):
        g = rich_graph()
        a, b = to_cypher(g), to_cypher(g)
        assert a == b
        assert a.startswith("MERGE") and "MATCH" in a

    def test_graphrag_export_shape(self):
        g = rich_graph()
        doc = to_graphrag(g)
        assert len(doc["entities"]) == len(g.nodes)
        assert len(doc["relationships"]) == len(g.relationships)
        assert all("description" in e for e in doc["entities"])

    def test_engine_serialize_dispatch(self):
        g = rich_graph()
        assert ENGINE.serialize(g, "json") == g.to_dict()
        assert isinstance(ENGINE.serialize(g, "cypher"), str)
        assert isinstance(ENGINE.serialize(g, "graphrag"), dict)

    def test_unknown_format_raises(self):
        with pytest.raises(KeyError):
            ENGINE.serialize(rich_graph(), "does-not-exist")

    def test_custom_serializer_registration(self):
        from crawler.graph.intelligence import GraphSerializer

        class CountSerializer(GraphSerializer):
            name = "count"
            fmt = "count"

            def serialize(self, graph):
                return len(graph.nodes)

        eng = KnowledgeGraphEngine()
        eng.register_serializer(CountSerializer())
        g = rich_graph()
        assert eng.serialize(g, "count") == len(g.nodes)
        assert "count" in eng.formats


# --------------------------------------------------------------------------- #
# 10. Validation
# --------------------------------------------------------------------------- #


class TestValidation:
    def setup_method(self):
        self.validator = DefaultGraphValidator()

    def _prov(self):
        return [Provenance("graph", "ref", "id", "test")]

    def test_clean_graph_has_no_errors(self):
        g = rich_graph()
        assert g.statistics.error_count == 0
        assert not g.has_errors

    def test_duplicate_id(self):
        nodes = [new_node("x", NodeType.CLAUSE, "x", provenance=self._prov()),
                 new_node("x", NodeType.CLAUSE, "x", provenance=self._prov())]
        kinds = {f.kind for f in self.validator.validate(nodes, [])}
        assert "duplicate_id" in kinds

    def test_missing_provenance(self):
        nodes = [new_node("x", NodeType.CLAUSE, "x")]
        kinds = {f.kind for f in self.validator.validate(nodes, [])}
        assert "missing_provenance" in kinds

    def test_broken_edge(self):
        nodes = [new_node("a", NodeType.DOCUMENT, "a", provenance=self._prov())]
        edge = new_relationship(RelationshipType.HAS_CLAUSE, "a", "missing", [Evidence("x")])
        kinds = {f.kind for f in self.validator.validate(nodes, [edge])}
        assert "broken_edge" in kinds

    def test_orphan_node(self):
        nodes = [new_node("a", NodeType.DOCUMENT, "a", provenance=self._prov()),
                 new_node("b", NodeType.CLAUSE, "b", provenance=self._prov())]
        kinds = {f.kind for f in self.validator.validate(nodes, [])}
        assert "orphan_node" in kinds

    def test_self_loop_invalid_reference(self):
        nodes = [new_node("a", NodeType.CLAUSE, "a", provenance=self._prov())]
        edge = new_relationship(RelationshipType.DEPENDS_ON, "a", "a", [Evidence("x")])
        kinds = {f.kind for f in self.validator.validate(nodes, [edge])}
        assert "invalid_reference" in kinds

    def test_missing_evidence_invalid_reference(self):
        nodes = [new_node("a", NodeType.DOCUMENT, "a", provenance=self._prov()),
                 new_node("b", NodeType.CLAUSE, "b", provenance=self._prov())]
        edge = new_relationship(RelationshipType.HAS_CLAUSE, "a", "b", [])
        findings = self.validator.validate(nodes, [edge])
        assert any(f.kind == "invalid_reference" and f.severity == "warning" for f in findings)

    def test_illegal_cycle(self):
        nodes = [new_node("a", NodeType.DOCUMENT_VERSION, "a", provenance=self._prov()),
                 new_node("b", NodeType.DOCUMENT_VERSION, "b", provenance=self._prov())]
        edges = [new_relationship(RelationshipType.VERSION_OF, "a", "b", [Evidence("x")]),
                 new_relationship(RelationshipType.VERSION_OF, "b", "a", [Evidence("x")])]
        kinds = {f.kind for f in self.validator.validate(nodes, edges)}
        assert "illegal_cycle" in kinds

    def test_symmetric_pair_is_not_a_cycle(self):
        nodes = [new_node("a", NodeType.RISK, "a", provenance=self._prov()),
                 new_node("b", NodeType.RISK, "b", provenance=self._prov())]
        # related_to in both directions is legitimate, not an illegal cycle.
        edges = [new_relationship(RelationshipType.RELATED_TO, "a", "b", [Evidence("x")]),
                 new_relationship(RelationshipType.RELATED_TO, "b", "a", [Evidence("x")])]
        kinds = {f.kind for f in self.validator.validate(nodes, edges)}
        assert "illegal_cycle" not in kinds


# --------------------------------------------------------------------------- #
# 3. Versioning
# --------------------------------------------------------------------------- #


class TestVersioning:
    def test_versions_share_document_with_supersedes(self):
        g = ENGINE.build_documents([
            {"clause": cdoc([clause("c", "INTEREST")], ref="kfs.pdf"), "reference": "kfs.pdf", "version": "v1"},
            {"clause": cdoc([clause("c", "INTEREST")], ref="kfs.pdf"), "reference": "kfs.pdf", "version": "v2"},
        ])
        assert len(g.nodes_of(NodeType.DOCUMENT)) == 1
        assert len(g.nodes_of(NodeType.DOCUMENT_VERSION)) == 2
        assert len(g.relationships_of(RelationshipType.VERSION_OF)) == 2
        supersedes = g.relationships_of(RelationshipType.SUPERSEDES)
        assert len(supersedes) == 1
        assert supersedes[0].source_id == version_node_id("kfs.pdf", "v2")  # newer supersedes older

    def test_natural_version_order(self):
        g = ENGINE.build_documents([
            {"reference": "k.pdf", "version": "v2"},
            {"reference": "k.pdf", "version": "v10"},
        ])
        supersedes = g.relationships_of(RelationshipType.SUPERSEDES)
        assert supersedes and supersedes[0].source_id == version_node_id("k.pdf", "v10")

    def test_generated_from_links_content_to_version(self):
        g = ENGINE.build(clause=cdoc([clause("c", "INTEREST")], ref="k.pdf"), reference="k.pdf", version="v1")
        assert RelationshipType.GENERATED_FROM in rel_types_of(g)

    def test_explicit_supersedes_reference(self):
        g = ENGINE.build_documents([
            {"reference": "k_v1.pdf", "version": "v1"},
            {"reference": "k_v2.pdf", "version": "v2", "supersedes": "k_v1.pdf"},
        ])
        assert g.relationships_of(RelationshipType.SUPERSEDES)


# --------------------------------------------------------------------------- #
# Duplicate detection
# --------------------------------------------------------------------------- #


class TestDuplicateDetection:
    def test_content_hash_links_duplicates(self):
        g = ENGINE.build_documents([
            {"clause": cdoc([clause("c", "INTEREST")], ref="a.pdf"), "reference": "a.pdf", "content_hash": "deadbeef"},
            {"clause": cdoc([clause("c", "INTEREST")], ref="b.pdf"), "reference": "b.pdf", "content_hash": "deadbeef"},
        ])
        dup = [r for r in g.relationships if r.type == RelationshipType.DUPLICATES]
        doc_ids = {document_node_id("a.pdf"), document_node_id("b.pdf")}
        assert any({r.source_id, r.target_id} == doc_ids for r in dup)

    def test_distinct_content_hash_no_duplicate(self):
        g = ENGINE.build_documents([
            {"reference": "a.pdf", "content_hash": "aaaa"},
            {"reference": "b.pdf", "content_hash": "bbbb"},
        ])
        assert not [r for r in g.relationships if r.type == RelationshipType.DUPLICATES]


# --------------------------------------------------------------------------- #
# 8. Strategy architecture / pluggability
# --------------------------------------------------------------------------- #


class TestStrategyArchitecture:
    def test_abstract_builder_cannot_instantiate(self):
        with pytest.raises(TypeError):
            GraphBuilder()

    def test_custom_builder_plugs_in(self):
        from crawler.graph.intelligence import BuildResult

        class OneNodeBuilder(GraphBuilder):
            name = "stub"

            def build(self, source):
                node = new_node("only", NodeType.DOCUMENT, source.reference,
                                provenance=[Provenance("graph", source.reference)])
                return BuildResult(nodes=[node], relationships=[])

        eng = KnowledgeGraphEngine(builder=OneNodeBuilder())
        g = eng.build(clause=cdoc([clause("c", "INTEREST")]), reference="k")
        assert [n.id for n in g.nodes] == ["only"]
        assert g.metadata["builder"] == "stub"

    def test_default_strategies_named(self):
        assert DefaultGraphBuilder().name and DefaultEntityResolver().name and ConfigRelationshipResolver().name


# --------------------------------------------------------------------------- #
# 5. Thread safety
# --------------------------------------------------------------------------- #


class TestThreadSafety:
    def test_default_engine_cached(self):
        assert get_default_engine() is get_default_engine()

    def test_concurrent_builds_are_deterministic(self):
        expected = json.dumps(rich_graph().to_dict(), sort_keys=True)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: json.dumps(rich_graph().to_dict(), sort_keys=True), range(32)))
        assert all(r == expected for r in results)

    def test_shared_engine_across_threads(self):
        eng = get_default_engine()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            counts = list(pool.map(lambda i: eng.build(clause=cdoc([clause("c", "INTEREST")], ref=f"d{i}.pdf"),
                                                       reference=f"d{i}.pdf").statistics.node_count, range(50)))
        assert all(c > 0 for c in counts)


# --------------------------------------------------------------------------- #
# 7. Never crash / malformed inputs
# --------------------------------------------------------------------------- #


class TestNeverCrash:
    def test_all_none(self):
        g = ENGINE.build()
        assert isinstance(g, GraphDocument)

    def test_malformed_clause_document(self):
        g = ENGINE.build(clause=NS(clauses="not-a-list", missing_mandatory=None), reference="k")
        assert isinstance(g, GraphDocument)

    def test_garbage_inputs(self):
        g = ENGINE.build(classification=123, ocr="nonsense", clause=object(), reference="k")
        assert isinstance(g, GraphDocument)

    def test_build_documents_skips_unsupported_items(self):
        g = ENGINE.build_documents([123, "junk", None,
                                    {"clause": cdoc([clause("c", "INTEREST")], ref="ok.pdf"), "reference": "ok.pdf"}])
        assert g.node_by_id(document_node_id("ok.pdf")) is not None

    def test_empty_documents_list(self):
        g = ENGINE.build_documents([])
        assert g.is_empty

    def test_partial_inputs_only_financial(self):
        g = ENGINE.build(financial=fdoc([field("f1", "INTEREST_RATE", 10.0)]), reference="k")
        assert NodeType.INTEREST_RATE in types_of(g)

    def test_source_document_accepted_directly(self):
        src = SourceDocument(reference="direct.pdf", document_type="KFS")
        g = ENGINE.build_documents([src])
        assert g.node_by_id(document_node_id("direct.pdf")) is not None


# --------------------------------------------------------------------------- #
# Stress
# --------------------------------------------------------------------------- #


class TestStress:
    def test_many_documents(self):
        items = []
        for i in range(40):
            ref = f"doc{i}.pdf"
            items.append({
                "classification": clf(inst="HDFC Bank" if i % 2 else "ICICI Bank"),
                "clause": cdoc([clause(f"c{j}", "INTEREST", rbi=["RBI X"]) for j in range(15)], ref=ref),
                "financial": fdoc([field(f"f{j}", "INTEREST_RATE", float(j)) for j in range(8)], ref=ref),
                "reference": ref,
            })
        g = ENGINE.build_documents(items)
        assert g.statistics.document_count == 40
        # Shared institutions (2) and the single shared regulation collapse across docs.
        assert len(g.nodes_of(NodeType.INSTITUTION)) == 2
        assert len(g.nodes_of(NodeType.REGULATION)) == 1
        assert g.statistics.error_count == 0

    def test_stress_is_deterministic(self):
        items = [{"clause": cdoc([clause(f"c{j}", "INTEREST") for j in range(10)], ref=f"d{i}.pdf"),
                  "reference": f"d{i}.pdf"} for i in range(25)]
        a = json.dumps(ENGINE.build_documents(items).to_dict(), sort_keys=True)
        b = json.dumps(ENGINE.build_documents(items).to_dict(), sort_keys=True)
        assert a == b


# --------------------------------------------------------------------------- #
# Named entities (structured channel only — no NER here)
# --------------------------------------------------------------------------- #


class TestNamedEntities:
    def test_entities_channel_creates_mention_edges(self):
        g = ENGINE.build(
            clause=cdoc([clause("c", "INTEREST")], ref="k.pdf"), reference="k.pdf",
            entities=[{"type": "Person", "name": "A. Borrower"}, EntityView(type="Date", name="2024-01-01")],
        )
        assert NodeType.PERSON in types_of(g) and NodeType.DATE in types_of(g)
        assert RelationshipType.MENTIONS in rel_types_of(g)

    def test_ocr_metadata_date_becomes_entity(self):
        g = ENGINE.build(ocr=NS(metadata={"creation_date": "2024-06-01"}, language="en", full_text="x"),
                         clause=cdoc([clause("c", "INTEREST")], ref="k.pdf"), reference="k.pdf")
        assert NodeType.DATE in types_of(g)


# --------------------------------------------------------------------------- #
# Integration with the real frozen Clause / Financial / Risk engines
# --------------------------------------------------------------------------- #


class TestIntegration:
    def _pipeline(self, text, ref):
        from crawler.clauses.intelligence import ClauseIntelligenceEngine
        from crawler.financial.intelligence import FinancialIntelligenceEngine
        from crawler.risk.intelligence import RiskIntelligenceEngine

        cd = ClauseIntelligenceEngine().analyze_text(text, document_type="KFS", reference=ref)
        fd = FinancialIntelligenceEngine().analyze(cd)
        rd = RiskIntelligenceEngine().analyze(cd, fd, document_type="KFS", reference=ref)
        return cd, fd, rd

    def test_end_to_end_single_document(self):
        text = (
            "KEY FACTS STATEMENT\n"
            "1. Interest Rate\nThe rate of interest is 24% per annum.\n"
            "2. Penal Interest\nPenal charges of 3% per month apply.\n"
            "3. Processing Fee\nA processing fee of Rs. 10,000 is charged.\n"
        )
        cd, fd, rd = self._pipeline(text, "kfs.pdf")
        g = KnowledgeGraphEngine().build(clause=cd, financial=fd, risk=rd, document_type="KFS", reference="kfs.pdf")
        assert NodeType.CLAUSE in types_of(g)
        assert NodeType.INTEREST_RATE in types_of(g)
        assert NodeType.RISK in types_of(g)
        assert g.statistics.error_count == 0
        json.dumps(g.to_dict())  # serialisable

    def test_end_to_end_cross_document(self):
        cd1, fd1, rd1 = self._pipeline("1. Interest Rate\nThe rate of interest is 24% per annum.", "kfs.pdf")
        cd2, fd2, rd2 = self._pipeline("1. Interest Rate\nThe rate of interest is 12% per annum.", "mitc.pdf")
        g = KnowledgeGraphEngine().build_documents([
            {"clause": cd1, "financial": fd1, "risk": rd1, "reference": "kfs.pdf"},
            {"clause": cd2, "financial": fd2, "risk": rd2, "reference": "mitc.pdf"},
        ])
        assert g.statistics.document_count == 2
        assert len(g.nodes_of(NodeType.DOCUMENT)) == 2
        assert g.statistics.error_count == 0


# --------------------------------------------------------------------------- #
# Regression — frozen modules remain importable and functional
# --------------------------------------------------------------------------- #


class TestFrozenUntouched:
    def test_legacy_risk_engine_still_works(self):
        from crawler.risk.engine import assess_risk

        assert assess_risk([{"type": "ASSET_SEIZURE", "confidence": 1.0}])["risk_level"] == "DANGEROUS"

    def test_risk_intelligence_engine_unaffected(self):
        from crawler.risk.intelligence import RiskIntelligenceEngine

        rd = RiskIntelligenceEngine().analyze(None, fdoc([field("f1", "INTEREST_RATE", 22.0)]))
        assert rd.risks
