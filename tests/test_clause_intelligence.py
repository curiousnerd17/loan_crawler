"""Comprehensive tests for the Clause Intelligence Engine (requirement 16).

Covers KFS / MITC / Loan Agreement / Sanction Letter, multi-page, duplicates,
missing clauses, contradictions, multilingual and low-confidence cases, plus
explainability, RBI mapping, relationships, multi-document comparison, the OCR
output-model integration, pluggability and error handling.
"""

from __future__ import annotations

import json

import pytest

from crawler.clauses.intelligence import (
    ClauseClassifier,
    ClauseIntelligenceEngine,
    ClauseNormalizer,
    ClauseType,
    Classification,
    RelationshipType,
    RuleBasedClauseClassifier,
    SourceLine,
    StructuralSegmenter,
    get_default_engine,
    load_clause_rules,
    load_rbi_rules,
    normalize_text,
)
from crawler.clauses.intelligence.interfaces import ClauseSegment

# Frozen OCR output model (integration target — requirement 17).
from crawler.ocr.models import (
    BlockRole,
    BoundingBox,
    OcrDocument,
    OcrPage,
    PageKind,
    PdfKind,
    TextBlock,
)


ENGINE = ClauseIntelligenceEngine()


# --------------------------------------------------------------------------- #
# Document fixtures
# --------------------------------------------------------------------------- #

KFS_TEXT = """KEY FACTS STATEMENT
1. Interest Rate
The rate of interest is 12% per annum on a reducing balance basis.
2. Penal Interest
Penal charges of 2% per month apply on overdue amounts.
3. Processing Fee
A processing fee of Rs. 5,000 is payable upfront.
4. EMI
The equated monthly installment is Rs. 11,200.
5. Repayment
The repayment tenure is 24 months.
6. Prepayment
Part-payment is allowed subject to clause 4.
7. Foreclosure
Foreclosure charges of 4% of the outstanding principal apply.
8. Other Charges
Bounce charges of Rs. 500 per instance apply.
"""

MITC_TEXT = """MOST IMPORTANT TERMS AND CONDITIONS
1. Interest Rate
Interest rate of 10% per annum is charged.
2. Penal Interest
Late payment charges of 2% per month are levied.
3. Security
The loan is secured by hypothecation of the vehicle.
4. Insurance
Credit life insurance premium of Rs. 3,000 is applicable.
5. Recovery
The recovery process follows the fair practices code.
6. Prepayment
Prepayment is permitted after 6 months.
7. Foreclosure
Foreclosure charges of 3% apply.
"""

LOAN_AGREEMENT_TEXT = """LOAN AGREEMENT
1. Interest
Interest shall accrue at 11% per annum.
2. Events of Default
Default occurs on non-payment for 90 days.
3. Security
The borrower creates a mortgage over the property.
4. Recovery
On default the lender may initiate recovery proceedings.
5. Jurisdiction
This agreement is subject to the jurisdiction of courts of Mumbai.
6. Arbitration
Disputes shall be referred to a sole arbitrator.
7. Prepayment
Prepayment is allowed with notice.
8. Foreclosure
Foreclosure is permitted as per clause 7.
"""

SANCTION_LETTER_TEXT = """SANCTION LETTER
1. Interest Rate
The sanctioned rate of interest is 13% per annum.
2. EMI
Your equated monthly installment is Rs. 9,800.
3. Processing Fee
Processing fee of Rs. 4,000 has been deducted.
4. Charges
Service charges as per the schedule of charges apply.
5. Repayment
Repayment tenure is 36 months.
"""


# --------------------------------------------------------------------------- #
# 1. Segmentation
# --------------------------------------------------------------------------- #


class TestSegmentation:
    def test_numbered_clauses_split(self):
        doc = ENGINE.analyze_text(KFS_TEXT, document_type="KFS")
        assert len(doc.clauses) >= 8

    def test_clause_not_split_mid_sentence(self):
        # A wrapped multi-line clause stays one clause.
        text = "1. Interest Rate\nThe rate of interest shall be\ntwelve percent per annum\npayable monthly."
        doc = ENGINE.analyze_text(text, document_type="KFS")
        interest = doc.clauses_of(ClauseType.INTEREST)
        assert len(interest) == 1
        assert "payable monthly" in interest[0].original_text

    def test_multi_page_clause_keeps_all_pages(self):
        seg = StructuralSegmenter().segment(
            [
                SourceLine("1. The borrower shall repay the loan in equated monthly", 1),
                SourceLine("installments over the agreed tenure without delay.", 2),
            ]
        )
        assert len(seg) == 1
        assert seg[0].source_pages == [1, 2]

    def test_annexure_and_schedule_headings(self):
        seg = StructuralSegmenter().segment(
            [
                SourceLine("SCHEDULE OF CHARGES", 1),
                SourceLine("1. Processing fee of Rs. 5,000.", 1),
            ]
        )
        assert seg[0].heading.upper().startswith("SCHEDULE")


# --------------------------------------------------------------------------- #
# 2 + 4 + 5. Classification, metadata, explainability
# --------------------------------------------------------------------------- #


class TestClassificationAndExplainability:
    def test_kfs_clause_types(self):
        doc = ENGINE.analyze_text(KFS_TEXT, document_type="KFS")
        found = {c.clause_type for c in doc.clauses}
        for expected in (
            ClauseType.INTEREST,
            ClauseType.PENAL_INTEREST,
            ClauseType.PROCESSING_FEE,
            ClauseType.EMI,
            ClauseType.FORECLOSURE,
            ClauseType.PREPAYMENT,
        ):
            assert expected in found

    def test_every_clause_has_required_metadata(self):
        doc = ENGINE.analyze_text(KFS_TEXT, document_type="KFS", reference="kfs.pdf")
        for c in doc.clauses:
            assert c.clause_id
            assert isinstance(c.clause_type, ClauseType)
            assert isinstance(c.confidence, float)
            assert c.original_text
            assert c.normalized_text
            assert c.reasoning                     # never unexplained (req 5)
            assert c.document_reference == "kfs.pdf"

    def test_classified_clauses_carry_evidence(self):
        doc = ENGINE.analyze_text(KFS_TEXT, document_type="KFS")
        for c in doc.clauses:
            if c.clause_type != ClauseType.UNKNOWN:
                assert c.evidence, f"{c.clause_type} has no evidence"
                assert all(e.matched_text for e in c.evidence)

    def test_unknown_for_low_confidence(self):
        doc = ENGINE.analyze_text("1. The weather today is pleasant and the garden looks green.", document_type="OTHER")
        assert doc.clauses
        assert doc.clauses[0].clause_type == ClauseType.UNKNOWN
        assert "UNKNOWN" in doc.clauses[0].reasoning or "confidence" in doc.clauses[0].reasoning


# --------------------------------------------------------------------------- #
# 3. Normalization
# --------------------------------------------------------------------------- #


class TestNormalization:
    @pytest.mark.parametrize("phrase", ["late payment fee", "delay charges", "penal charges", "default interest"])
    def test_penal_interest_synonyms(self, phrase):
        assert ClauseNormalizer().canonical_for(phrase) == ClauseType.PENAL_INTEREST

    def test_normalize_text_dehyphenates(self):
        assert "prepayment" in normalize_text("pre-\npayment is allowed")

    def test_different_wording_same_canonical(self):
        a = ENGINE.analyze_text("1. Late payment charges of 2% apply.", document_type="KFS")
        b = ENGINE.analyze_text("1. Penal interest of 2% applies.", document_type="KFS")
        assert a.clauses[0].clause_type == ClauseType.PENAL_INTEREST
        assert b.clauses[0].clause_type == ClauseType.PENAL_INTEREST


# --------------------------------------------------------------------------- #
# 6 + 9. RBI mapping + missing clauses (config-driven)
# --------------------------------------------------------------------------- #


class TestRbiMapping:
    def test_rbi_rules_are_config_driven(self):
        cfg = load_rbi_rules()
        assert ClauseType.INTEREST in cfg.mandatory_for("KFS")
        assert cfg.reference_for(ClauseType.PENAL_INTEREST)

    def test_clauses_get_rbi_references(self):
        doc = ENGINE.analyze_text(KFS_TEXT, document_type="KFS")
        penal = doc.clauses_of(ClauseType.PENAL_INTEREST)[0]
        assert penal.rbi_references

    def test_missing_mandatory_detected(self):
        # A KFS missing EMI/Repayment/Charges should report them as missing.
        doc = ENGINE.analyze_text(
            "KEY FACTS STATEMENT\n1. Interest rate is 12% per annum.\n2. Processing fee Rs. 5,000.",
            document_type="KFS",
        )
        missing = {m.clause_type for m in doc.missing_mandatory}
        assert ClauseType.EMI in missing
        assert all(m.rbi_reference is not None for m in doc.missing_mandatory)

    def test_no_missing_when_not_mandated(self):
        doc = ENGINE.analyze_text("1. Random clause about office hours.", document_type="UNKNOWN")
        assert doc.missing_mandatory == []


# --------------------------------------------------------------------------- #
# 7. Relationships
# --------------------------------------------------------------------------- #


class TestRelationships:
    def test_depends_on_reference(self):
        doc = ENGINE.analyze_text(
            "1. Interest is 10% per annum.\n2. Prepayment is allowed subject to clause 1.", document_type="KFS"
        )
        rels = [r for c in doc.clauses for r in c.relationships]
        assert any(r.type == RelationshipType.DEPENDS_ON for r in rels)

    def test_overrides_and_extends(self):
        doc = ENGINE.analyze_text(
            "1. Interest is 10%.\n2. Notwithstanding clause 1, interest is 9%.\n"
            "3. In addition to clause 1, a fee applies.",
            document_type="LOAN_AGREEMENT",
        )
        rels = {r.type for c in doc.clauses for r in c.relationships}
        assert RelationshipType.OVERRIDES in rels
        assert RelationshipType.EXTENDS in rels


# --------------------------------------------------------------------------- #
# 8. Duplicate detection
# --------------------------------------------------------------------------- #


class TestDuplicates:
    def test_duplicate_clause_merged_with_all_pages(self):
        clause = "1. The lender may initiate foreclosure proceedings upon default."
        seg = StructuralSegmenter().segment([SourceLine(clause, 2), SourceLine(clause, 6)])
        # Two identical segments → engine merges to one clause retaining both pages.
        doc = ENGINE._analyze_lines(
            [SourceLine(clause, 2), SourceLine(clause, 6)], "LOAN_AGREEMENT", "doc", "en"
        )
        fores = doc.clauses_of(ClauseType.FORECLOSURE)
        assert len(fores) == 1
        assert fores[0].source_pages == [2, 6]

    def test_value_conflict_not_merged(self):
        doc = ENGINE.analyze_text(
            "1. Foreclosure charges of 4% apply.\n2. Foreclosure charges of 2% apply.", document_type="LOAN_AGREEMENT"
        )
        assert len(doc.clauses_of(ClauseType.FORECLOSURE)) == 2  # contradiction, not duplicate


# --------------------------------------------------------------------------- #
# 10. Contradiction detection
# --------------------------------------------------------------------------- #


class TestContradictions:
    def test_conflicting_foreclosure_charges(self):
        doc = ENGINE.analyze_text(
            "1. Foreclosure charges of 4% apply.\n2. Foreclosure charges of 2% apply.", document_type="LOAN_AGREEMENT"
        )
        assert doc.contradictions
        con = doc.contradictions[0]
        assert con.clause_type == ClauseType.FORECLOSURE
        assert {con.value_a, con.value_b} == {4.0, 2.0}

    def test_contradiction_links_both_clauses(self):
        doc = ENGINE.analyze_text(
            "1. Penal interest of 2% per month.\n2. Penal charges of 3% per month.", document_type="MITC"
        )
        contradicts = [r for c in doc.clauses for r in c.relationships if r.type == RelationshipType.CONTRADICTS]
        assert len(contradicts) == 2  # bidirectional

    def test_no_contradiction_when_values_match(self):
        doc = ENGINE.analyze_text(
            "1. Foreclosure charges of 4% apply.\n2. Foreclosure charges of 4% apply.", document_type="LOAN_AGREEMENT"
        )
        assert doc.contradictions == []


# --------------------------------------------------------------------------- #
# 11. Multi-document comparison
# --------------------------------------------------------------------------- #


class TestMultiDocument:
    def test_inconsistency_across_documents(self):
        kfs = ENGINE.analyze_text(KFS_TEXT, document_type="KFS", reference="kfs.pdf")
        mitc = ENGINE.analyze_text(MITC_TEXT, document_type="MITC", reference="mitc.pdf")
        comparison = ENGINE.compare([kfs, mitc])
        kinds = {f.kind for f in comparison.findings}
        assert "inconsistency" in kinds        # 12% vs 10% interest
        assert "missing_disclosure" in kinds
        interest = [f for f in comparison.findings if f.clause_type == ClauseType.INTEREST and f.kind == "inconsistency"]
        assert interest

    def test_sanction_letter_and_agreement(self):
        sl = ENGINE.analyze_text(SANCTION_LETTER_TEXT, document_type="SANCTION_LETTER", reference="sl.pdf")
        la = ENGINE.analyze_text(LOAN_AGREEMENT_TEXT, document_type="LOAN_AGREEMENT", reference="la.pdf")
        assert sl.clauses and la.clauses
        comparison = ENGINE.compare([sl, la])
        assert comparison.documents == ["sl.pdf", "la.pdf"]


# --------------------------------------------------------------------------- #
# 12. Output model
# --------------------------------------------------------------------------- #


class TestOutputModel:
    def test_document_is_json_serialisable(self):
        doc = ENGINE.analyze_text(KFS_TEXT, document_type="KFS")
        payload = json.dumps(doc.to_dict())
        assert '"clauses"' in payload and '"clause_type"' in payload and '"reasoning"' in payload

    def test_clause_to_dict_has_evidence_and_relationships(self):
        doc = ENGINE.analyze_text(
            "1. Interest is 10%.\n2. Prepayment allowed subject to clause 1.", document_type="KFS"
        )
        d = doc.clauses[-1].to_dict()
        assert "evidence" in d and "relationships" in d and "rbi_references" in d


# --------------------------------------------------------------------------- #
# 13. Architecture: pluggable classifier (Strategy / DI)
# --------------------------------------------------------------------------- #


class TestPluggability:
    def test_abstract_classifier_cannot_instantiate(self):
        with pytest.raises(TypeError):
            ClauseClassifier()

    def test_custom_classifier_plugs_in(self):
        class AlwaysInterest(ClauseClassifier):
            name = "always-interest"

            def classify(self, segment: ClauseSegment) -> Classification:
                return Classification(ClauseType.INTEREST, 0.99, [], "stub")

        engine = ClauseIntelligenceEngine(classifier=AlwaysInterest())
        doc = engine.analyze_text("1. Anything at all here.", document_type="KFS")
        assert doc.clauses[0].clause_type == ClauseType.INTEREST
        assert doc.metadata["classifier"] == "always-interest"


# --------------------------------------------------------------------------- #
# 14. Performance: cached config
# --------------------------------------------------------------------------- #


class TestPerformance:
    def test_clause_rules_cached(self):
        assert load_clause_rules() is load_clause_rules()

    def test_default_engine_cached(self):
        assert get_default_engine() is get_default_engine()


# --------------------------------------------------------------------------- #
# 15. Error handling & multilingual
# --------------------------------------------------------------------------- #


class TestErrorHandling:
    def test_empty_text(self):
        doc = ENGINE.analyze_text("", document_type="KFS")
        assert doc.clauses == []

    def test_none_ocr_document_does_not_crash(self):
        doc = ENGINE.analyze(None, reference="x.pdf")
        assert doc.clauses == []

    def test_malformed_ocr_object_does_not_crash(self):
        class Broken:
            pages = "not-a-list"

        doc = ENGINE.analyze(Broken(), reference="b.pdf")
        assert isinstance(doc.clauses, list)

    def test_multilingual_clause_does_not_crash(self):
        hindi = "1. ब्याज दर प्रति वर्ष 12 प्रतिशत है।\n2. विलंब शुल्क लागू होगा।"
        doc = ENGINE.analyze_text(hindi, document_type="KFS", language="hi")
        assert isinstance(doc.clauses, list)
        assert doc.language == "hi"


# --------------------------------------------------------------------------- #
# 17. Integration with the frozen OCR output model
# --------------------------------------------------------------------------- #


class TestOcrIntegration:
    def _ocr_doc(self):
        def block(text, role=BlockRole.BODY, order=0):
            return TextBlock(
                text=text, confidence=1.0, bbox=BoundingBox(0, 0, 1, 1),
                page_number=1, role=role, reading_order=order,
            )

        blocks = [
            block("CONFIDENTIAL — BANK USE ONLY", role=BlockRole.HEADER, order=0),
            block("1. Interest Rate", order=1),
            block("The rate of interest is 12% per annum.", order=2),
            block("2. Penal Interest", order=3),
            block("Penal charges of 2% per month apply.", order=4),
            block("Page 1 of 1", role=BlockRole.PAGE_NUMBER, order=5),
        ]
        page = OcrPage(page_number=1, kind=PageKind.DIGITAL, width=595, height=842, text_blocks=blocks)
        return OcrDocument(
            status="ok", pdf_kind=PdfKind.DIGITAL, page_count=1, pages=[page],
            language="en", metadata={"document_type": "KFS", "source": "kfs.pdf"},
        )

    def test_analyze_consumes_ocr_document(self):
        doc = ENGINE.analyze(self._ocr_doc())
        assert doc.document_type == "KFS"
        assert doc.document_reference == "kfs.pdf"
        types = {c.clause_type for c in doc.clauses}
        assert ClauseType.INTEREST in types and ClauseType.PENAL_INTEREST in types

    def test_header_footer_excluded_from_clauses(self):
        doc = ENGINE.analyze(self._ocr_doc())
        all_text = " ".join(c.original_text for c in doc.clauses)
        assert "CONFIDENTIAL" not in all_text
        assert "Page 1 of 1" not in all_text


# --------------------------------------------------------------------------- #
# Backward compatibility: frozen legacy clause extractor untouched
# --------------------------------------------------------------------------- #


class TestLegacyUntouched:
    def test_legacy_extract_clauses_still_works(self):
        from crawler.clauses.engine import extract_clauses

        clauses = extract_clauses(text="This agreement allows foreclosure upon default.")
        assert any(c.get("clause_type") == "FORECLOSURE" for c in clauses)


# --------------------------------------------------------------------------- #
# Audit fixes: H1, M1, M2, M3
# --------------------------------------------------------------------------- #


class _FakeTable:
    """Duck-typed stand-in for the OCR Table model (rows/position/page)."""

    def __init__(self, rows, reading_order=99, page_number=1):
        self.rows = rows
        self.reading_order = reading_order
        self.page_number = page_number


class TestH1NoFalseSplitting:
    def test_titlecase_continuation_line_does_not_split(self):
        # Real loan-agreement layout: a wrapped clause whose middle line is a
        # title-case fragment must stay ONE clause (not split).
        text = (
            "1. Rate of Interest\n"
            "The interest payable on the facility shall be computed on the\n"
            "Reducing Balance Method\n"
            "at the rate specified in the Schedule and shall be 12% per annum."
        )
        doc = ENGINE.analyze_text(text, document_type="LOAN_AGREEMENT")
        interest = doc.clauses_of(ClauseType.INTEREST)
        assert len(interest) == 1
        assert "Reducing Balance Method" in interest[0].original_text
        assert "12% per annum" in interest[0].original_text

    def test_strong_heading_still_splits(self):
        text = (
            "RATE OF INTEREST\nThe applicable rate is 12% per annum.\n"
            "EVENTS OF DEFAULT\nDefault occurs on non-payment for 90 days."
        )
        doc = ENGINE.analyze_text(text, document_type="LOAN_AGREEMENT")
        assert ClauseType.INTEREST in doc.clause_types
        assert ClauseType.DEFAULT in doc.clause_types

    def test_numbered_allcaps_remainder_is_a_clause_not_heading(self):
        # "4. EMI" must be a numbered clause, and must not pollute later clauses.
        text = (
            "KEY FACTS STATEMENT\n"
            "4. EMI\nThe equated monthly installment is Rs. 11,200.\n"
            "5. Repayment\nThe repayment tenure is 24 months.\n"
            "6. Other Charges\nBounce charges of Rs. 500 apply."
        )
        doc = ENGINE.analyze_text(text, document_type="KFS")
        types = {c.clause_type for c in doc.clauses}
        assert ClauseType.EMI in types
        assert ClauseType.REPAYMENT in types       # not polluted to KFS_MANDATORY
        assert ClauseType.CHARGES in types

    def test_inline_title_used_as_clause_heading(self):
        doc = ENGINE.analyze_text("1. Foreclosure\nForeclosure charges of 4% apply.", document_type="KFS")
        assert doc.clauses[0].heading == "Foreclosure"


class TestM1UnitAwareContradiction:
    def test_per_month_vs_per_annum_equal_no_contradiction(self):
        doc = ENGINE.analyze_text(
            "1. Penal interest of 2% per month.\n2. Penal interest of 24% per annum.", document_type="MITC"
        )
        assert doc.contradictions == []           # 2%/mo == 24%/yr

    @pytest.mark.parametrize(
        "second", ["36% per annum", "monthly rate of 4%", "4% per month", "annualized 30%"]
    )
    def test_genuine_rate_conflict_detected(self, second):
        doc = ENGINE.analyze_text(
            f"1. Penal interest of 2% per month.\n2. Penal interest of {second}.", document_type="MITC"
        )
        assert doc.contradictions

    def test_cross_doc_inconsistency_is_unit_aware(self):
        a = ENGINE.analyze_text("1. Interest of 1% per month.", document_type="KFS", reference="a")
        b = ENGINE.analyze_text("1. Interest of 12% per annum.", document_type="MITC", reference="b")
        findings = ENGINE.compare([a, b]).findings
        # 1%/mo == 12%/yr → must NOT be flagged inconsistent.
        assert not any(f.kind == "inconsistency" and f.clause_type == ClauseType.INTEREST for f in findings)


class TestM2OcrTables:
    def _doc_with_table(self):
        def block(text, order, role=BlockRole.BODY):
            return TextBlock(
                text=text, confidence=1.0, bbox=BoundingBox(0, 0, 1, 1),
                page_number=1, role=role, reading_order=order,
            )

        page = OcrPage(
            page_number=1, kind=PageKind.DIGITAL, width=595, height=842,
            text_blocks=[block("SCHEDULE OF CHARGES", 0), block("The following charges apply.", 1)],
        )
        page.tables = [
            _FakeTable(
                rows=[
                    ["Particulars", "Amount"],
                    ["Processing Fee", "Rs. 5,000"],
                    ["Penal Charges", "2% per month"],
                    ["Foreclosure Charges", "4%"],
                ],
                reading_order=2,
            )
        ]
        return OcrDocument(
            status="ok", pdf_kind=PdfKind.DIGITAL, page_count=1, pages=[page],
            language="en", metadata={"document_type": "KFS", "source": "kfs.pdf"},
        )

    def test_kfs_fee_table_rows_become_clauses(self):
        doc = ENGINE.analyze(self._doc_with_table())
        types = {c.clause_type for c in doc.clauses}
        assert ClauseType.PROCESSING_FEE in types
        assert ClauseType.PENAL_INTEREST in types
        assert ClauseType.FORECLOSURE in types

    def test_table_values_extracted(self):
        doc = ENGINE.analyze(self._doc_with_table())
        pf = doc.clauses_of(ClauseType.PROCESSING_FEE)[0]
        assert pf.extracted_values.get("amount") == 5000.0
        assert pf.source_page == 1                 # table position preserved (page)

    def test_multipage_prose_stays_continuous_with_tables(self):
        def block(text, order, page, role=BlockRole.BODY):
            return TextBlock(
                text=text, confidence=1.0, bbox=BoundingBox(0, 0, 1, 1),
                page_number=page, role=role, reading_order=order,
            )

        page1 = OcrPage(page_number=1, kind=PageKind.DIGITAL, width=1, height=1,
                        text_blocks=[block("1. The borrower shall repay the loan in equated monthly", 0, 1)])
        page2 = OcrPage(page_number=2, kind=PageKind.DIGITAL, width=1, height=1,
                        text_blocks=[block("installments over the agreed tenure.", 0, 2)])
        doc = OcrDocument(status="ok", pdf_kind=PdfKind.DIGITAL, page_count=2, pages=[page1, page2],
                          language="en", metadata={"document_type": "LOAN_AGREEMENT"})
        result = ENGINE.analyze(doc)
        # The clause spanning the page break stays a single clause across pages.
        spanning = [c for c in result.clauses if "equated monthly" in c.original_text]
        assert len(spanning) == 1
        assert spanning[0].source_pages == [1, 2]


class TestM3MissingDisclosureUsesRbi:
    def test_real_missing_disclosure_detected(self):
        # CHARGES is mandatory for MITC; disclosed in KFS, absent in MITC → flagged.
        kfs = ENGINE.analyze_text("1. Other Charges\nBounce charges of Rs. 500 apply.", document_type="KFS", reference="kfs")
        mitc = ENGINE.analyze_text("1. Interest is 10% per annum.", document_type="MITC", reference="mitc")
        findings = ENGINE.compare([kfs, mitc]).findings
        md = [(f.clause_type, f.documents) for f in findings if f.kind == "missing_disclosure"]
        assert (ClauseType.CHARGES, ["mitc"]) in md

    def test_no_cross_type_false_positive(self):
        # JURISDICTION is not mandatory for KFS → must NOT be a missing disclosure in KFS.
        kfs = ENGINE.analyze_text("1. Interest is 12% per annum.", document_type="KFS", reference="kfs")
        la = ENGINE.analyze_text(
            "1. Interest is 12% per annum.\n2. Jurisdiction is Mumbai courts.", document_type="LOAN_AGREEMENT", reference="la"
        )
        findings = ENGINE.compare([kfs, la]).findings
        assert not any(
            f.kind == "missing_disclosure" and f.clause_type == ClauseType.JURISDICTION for f in findings
        )
