"""Comprehensive tests for the Financial Intelligence Engine (requirement 14).

Covers KFS / MITC / Loan Agreement / Sanction Letter, OCR-table-derived clauses,
multiple currencies, percentages, fees, derived calculations, validation failures,
cross-document comparison, low-confidence and UNKNOWN cases, plus explainability,
relationships, pluggability and error handling.
"""

from __future__ import annotations

import json

import pytest

from crawler.clauses.intelligence import ClauseIntelligenceEngine
from crawler.financial.intelligence import (
    Calculator,
    ClauseView,
    Currency,
    FieldExtractor,
    FinancialFieldType as FT,
    FinancialIntelligenceEngine,
    FinancialRelationshipType,
    RateBasis,
    ValueKind,
    ValueNormalizer,
    get_default_engine,
    load_field_rules,
)

ENGINE = FinancialIntelligenceEngine()
CLAUSES = ClauseIntelligenceEngine()


def view(clause_id, clause_type, text, *, page=1, confidence=1.0, ref="doc"):
    return ClauseView(clause_id=clause_id, clause_type=clause_type, text=text,
                      source_page=page, confidence=confidence, document_reference=ref)


KFS = """KEY FACTS STATEMENT
1. Loan Amount
The sanctioned loan amount is Rs. 10,00,000.
2. Interest Rate
The rate of interest is 12% per annum.
3. Penal Interest
Penal charges of 2% per month apply on overdue amounts.
4. Processing Fee
A processing fee of Rs. 5,000 plus GST of 18% is payable.
5. EMI
The equated monthly installment is Rs. 11,200.
6. Foreclosure
Foreclosure charges of 4% of the outstanding apply.
"""


def kfs_financial():
    return ENGINE.analyze(CLAUSES.analyze_text(KFS, document_type="KFS", reference="kfs.pdf"))


# --------------------------------------------------------------------------- #
# 2. Normalization
# --------------------------------------------------------------------------- #


class TestNormalization:
    def setup_method(self):
        self.n = ValueNormalizer()

    @pytest.mark.parametrize("text,expected", [
        ("₹10 lakh", 1_000_000), ("Rs. 1,00,000", 100_000), ("Rs 1 crore", 10_000_000),
        ("$1,200", 1200), ("€500", 500), ("£750", 750), ("ten lakh", 1_000_000),
        ("twenty five thousand", 25_000),
    ])
    def test_currency(self, text, expected):
        assert self.n.currency(text).value == expected

    @pytest.mark.parametrize("symbol,currency", [("$100", Currency.USD), ("₹100", Currency.INR), ("€100", Currency.EUR), ("£100", Currency.GBP)])
    def test_currency_symbol(self, symbol, currency):
        assert self.n.currency(symbol).currency == currency

    @pytest.mark.parametrize("text,value", [("12%", 12.0), ("1.5%", 1.5), ("50 bps", 0.5), ("1/2 %", 0.5), ("12 per cent", 12.0)])
    def test_percent(self, text, value):
        assert self.n.percent(text).value == value

    def test_percent_per_month_annualized(self):
        tok = self.n.percent("2% per month")
        assert tok.basis == RateBasis.PER_MONTH
        assert tok.annualized == 24.0

    def test_duration_and_count(self):
        assert self.n.duration("24 months").value == 24
        assert self.n.duration("2 years").value == 24
        assert self.n.count("36 EMIs").value == 36


# --------------------------------------------------------------------------- #
# 1 + 3 + 4 + 5. Extraction, metadata, explainability, clause integration
# --------------------------------------------------------------------------- #


class TestExtraction:
    def test_kfs_fields_extracted(self):
        doc = kfs_financial()
        types = doc.field_types
        for expected in (FT.LOAN_AMOUNT, FT.INTEREST_RATE, FT.PENAL_INTEREST, FT.PROCESSING_FEE, FT.GST, FT.EMI_AMOUNT, FT.FORECLOSURE_CHARGES):
            assert expected in types, f"missing {expected}"

    def test_values_normalized(self):
        doc = kfs_financial()
        assert doc.fields_of(FT.LOAN_AMOUNT)[0].normalized_value == 1_000_000
        assert doc.fields_of(FT.INTEREST_RATE)[0].normalized_value == 12.0
        assert doc.fields_of(FT.PROCESSING_FEE)[0].normalized_value == 5000.0
        assert doc.fields_of(FT.GST)[0].normalized_value == 18.0

    def test_every_field_has_required_metadata(self):
        doc = kfs_financial()
        for f in doc.fields:
            assert f.field_id and isinstance(f.field_type, FT)
            assert f.raw_value != "" or f.derived
            assert isinstance(f.confidence, float)
            assert f.source_clause
            assert f.reasoning                       # never unexplained (req 4)

    def test_non_derived_fields_have_evidence(self):
        doc = kfs_financial()
        for f in doc.fields:
            if not f.derived and f.field_type != FT.UNKNOWN:
                assert f.evidence and f.evidence[0].matched_text

    def test_source_clause_links_back(self):
        cdoc = CLAUSES.analyze_text(KFS, document_type="KFS", reference="kfs.pdf")
        clause_ids = {c.clause_id for c in cdoc.clauses}
        fdoc = ENGINE.analyze(cdoc)
        for f in fdoc.fields:
            if not f.derived:
                assert f.source_clause in clause_ids

    def test_multiple_fields_from_one_clause(self):
        # Processing fee + GST live in the same clause.
        doc = ENGINE.analyze_clauses([view("c1", "PROCESSING_FEE", "a processing fee of rs. 5,000 plus gst of 18% is payable.")])
        assert doc.fields_of(FT.PROCESSING_FEE)[0].normalized_value == 5000.0
        assert doc.fields_of(FT.GST)[0].normalized_value == 18.0

    def test_unknown_value(self):
        doc = ENGINE.analyze_clauses([view("c1", "OTHER", "an amount of rs. 9,999 is referenced here without a label.")])
        assert FT.UNKNOWN in doc.field_types
        assert doc.fields_of(FT.UNKNOWN)[0].normalized_value == 9999.0

    def test_low_confidence_propagates(self):
        doc = ENGINE.analyze_clauses([view("c1", "INTEREST", "interest rate is 12% per annum.", confidence=0.4)])
        assert doc.fields_of(FT.INTEREST_RATE)[0].confidence < 0.5


# --------------------------------------------------------------------------- #
# Tables + multiple currencies + document types
# --------------------------------------------------------------------------- #


class TestDocumentsAndTables:
    def test_table_row_clause_yields_field(self):
        # The Clause engine turns OCR table rows into clauses; financial reads them.
        doc = ENGINE.analyze_clauses([view("t1", "CHARGES", "processing fee rs. 5,000"), view("t2", "PENAL_INTEREST", "penal charges 2% per month")])
        assert doc.fields_of(FT.PROCESSING_FEE)[0].normalized_value == 5000.0
        assert doc.fields_of(FT.PENAL_INTEREST)[0].normalized_value == 2.0

    def test_multiple_currencies(self):
        doc = ENGINE.analyze_clauses([
            view("c1", "PROCESSING_FEE", "processing fee of $1,200."),
            view("c2", "INSURANCE", "insurance premium of €500."),
        ])
        assert doc.fields_of(FT.PROCESSING_FEE)[0].currency == Currency.USD
        assert doc.fields_of(FT.INSURANCE_PREMIUM)[0].currency == Currency.EUR

    def test_sanction_letter(self):
        text = "SANCTION LETTER\n1. Sanctioned Amount\nThe sanctioned amount is Rs. 5,00,000.\n2. EMI\nEMI of Rs. 9,800."
        doc = ENGINE.analyze(CLAUSES.analyze_text(text, document_type="SANCTION_LETTER"))
        assert doc.fields_of(FT.SANCTION_AMOUNT)[0].normalized_value == 500_000
        assert doc.fields_of(FT.EMI_AMOUNT)[0].normalized_value == 9800.0


# --------------------------------------------------------------------------- #
# 9. Derived calculations
# --------------------------------------------------------------------------- #


class TestDerived:
    def test_annualized_penal_rate(self):
        doc = ENGINE.analyze_clauses([view("c1", "PENAL_INTEREST", "penal charges 2% per month.")])
        annual = [f for f in doc.fields_of(FT.PENAL_INTEREST) if f.derived]
        assert annual and annual[0].normalized_value == 24.0
        assert annual[0].basis == RateBasis.PER_ANNUM

    def test_total_payable_and_interest(self):
        doc = ENGINE.analyze_clauses([
            view("c1", "EMI", "emi of rs. 10,000."),
            view("c2", "REPAYMENT", "number of emis is 24 instalments."),
            view("c3", "INTEREST", "loan amount of rs. 2,00,000."),
        ])
        repay = doc.fields_of(FT.REPAYMENT_AMOUNT)
        assert repay and repay[0].derived and repay[0].normalized_value == 240000.0
        ti = doc.fields_of(FT.TOTAL_INTEREST)
        assert ti and ti[0].normalized_value == 40000.0

    def test_effective_annual_rate(self):
        doc = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 12% per annum.")])
        ear = doc.fields_of(FT.EFFECTIVE_INTEREST_RATE)
        assert ear and ear[0].derived
        assert 12.6 < ear[0].normalized_value < 12.8

    def test_fee_percentage(self):
        doc = ENGINE.analyze_clauses([
            view("c1", "PROCESSING_FEE", "processing fee of rs. 5,000."),
            view("c2", "INTEREST", "loan amount of rs. 10,00,000."),
        ])
        pct = [f for f in doc.fields_of(FT.PROCESSING_FEE) if f.derived and f.unit == "%"]
        assert pct and pct[0].normalized_value == 0.5

    def test_derived_marked_and_linked(self):
        doc = ENGINE.analyze_clauses([view("c1", "INTEREST", "interest rate is 12% per annum.")])
        linking = {FinancialRelationshipType.CALCULATED_FROM, FinancialRelationshipType.DERIVED_FROM}
        for f in doc.fields:
            if f.derived:
                assert any(r.type in linking for r in f.relationships)


# --------------------------------------------------------------------------- #
# 8. Validation
# --------------------------------------------------------------------------- #


class TestValidation:
    def test_impossible_percentage(self):
        doc = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 150% per annum.")])
        assert any(v.kind == "impossible_percentage" and v.severity == "error" for v in doc.validations)

    def test_conflicting_disclosure(self):
        doc = ENGINE.analyze_clauses([
            view("c1", "INTEREST", "rate of interest is 12% per annum."),
            view("c2", "INTEREST", "rate of interest is 15% per annum."),
        ])
        assert any(v.kind == "conflicting_disclosure" for v in doc.validations)

    def test_conflict_links_fields(self):
        doc = ENGINE.analyze_clauses([
            view("c1", "INTEREST", "rate of interest is 12% per annum."),
            view("c2", "INTEREST", "rate of interest is 15% per annum."),
        ])
        rels = [r for f in doc.fields for r in f.relationships if r.type == FinancialRelationshipType.CONFLICTS_WITH]
        assert rels

    def test_unit_aware_no_false_conflict(self):
        # 2%/month == 24%/annum → must NOT be a conflict.
        doc = ENGINE.analyze_clauses([
            view("c1", "PENAL_INTEREST", "penal interest of 2% per month."),
            view("c2", "PENAL_INTEREST", "penal interest of 24% per annum."),
        ])
        assert not any(v.kind == "conflicting_disclosure" for v in doc.validations)

    def test_duplicate_value(self):
        doc = ENGINE.analyze_clauses([
            view("c1", "PROCESSING_FEE", "processing fee of rs. 5,000."),
            view("c2", "PROCESSING_FEE", "processing fee of rs. 5,000."),
        ])
        assert any(v.kind == "duplicate" for v in doc.validations)


# --------------------------------------------------------------------------- #
# 6. Cross-document comparison
# --------------------------------------------------------------------------- #


class TestCrossDocument:
    def test_inconsistent_interest_rates(self):
        kfs = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 12% per annum.")], reference="kfs")
        mitc = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 10% per annum.")], reference="mitc")
        comparison = ENGINE.compare([kfs, mitc])
        assert any(f.kind == "inconsistency" and f.field_type == FT.INTEREST_RATE for f in comparison.findings)

    def test_cross_doc_unit_aware(self):
        a = ENGINE.analyze_clauses([view("c1", "PENAL_INTEREST", "penal interest 2% per month.")], reference="a")
        b = ENGINE.analyze_clauses([view("c1", "PENAL_INTEREST", "penal interest 24% per annum.")], reference="b")
        comparison = ENGINE.compare([a, b])
        assert not any(f.kind == "inconsistency" and f.field_type == FT.PENAL_INTEREST for f in comparison.findings)

    def test_missing_disclosure(self):
        # PROCESSING_FEE is mandatory for MITC, disclosed in KFS, absent in MITC.
        kfs = ENGINE.analyze_clauses([view("c1", "PROCESSING_FEE", "processing fee of rs. 5,000.")], document_type="KFS", reference="kfs")
        mitc = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 12% per annum.")], document_type="MITC", reference="mitc")
        comparison = ENGINE.compare([kfs, mitc])
        assert any(f.kind == "missing_disclosure" and f.field_type == FT.PROCESSING_FEE for f in comparison.findings)


# --------------------------------------------------------------------------- #
# 10 + 11 + 12. Output model, pluggability, performance
# --------------------------------------------------------------------------- #


class TestModelAndArchitecture:
    def test_document_json_serialisable(self):
        payload = json.dumps(kfs_financial().to_dict())
        assert '"fields"' in payload and '"normalized_value"' in payload and '"reasoning"' in payload

    def test_abstract_extractor_cannot_instantiate(self):
        with pytest.raises(TypeError):
            FieldExtractor()

    def test_custom_extractor_plugs_in(self):
        class StubExtractor(FieldExtractor):
            name = "stub"

            def extract(self, clause):
                from crawler.financial.intelligence import FinancialField
                return [FinancialField(
                    field_id="x", field_type=FT.LOAN_AMOUNT, normalized_value=42.0, raw_value="42",
                    currency=Currency.INR, unit="INR", source_clause=clause.clause_id, source_page=1,
                    confidence=0.9, reasoning="stub",
                )]

        engine = FinancialIntelligenceEngine(extractor=StubExtractor())
        doc = engine.analyze_clauses([view("c1", "INTEREST", "anything")])
        assert doc.fields_of(FT.LOAN_AMOUNT)[0].normalized_value == 42.0
        assert doc.metadata["extractor"] == "stub"

    def test_config_cached(self):
        assert load_field_rules() is load_field_rules()

    def test_default_engine_cached(self):
        assert get_default_engine() is get_default_engine()


# --------------------------------------------------------------------------- #
# 13. Error handling
# --------------------------------------------------------------------------- #


class TestErrorHandling:
    def test_none_document(self):
        assert ENGINE.analyze(None, reference="x").fields == []

    def test_malformed_document(self):
        class Broken:
            clauses = "not-a-list"

        assert isinstance(ENGINE.analyze(Broken()).fields, list)

    def test_empty_clause_list(self):
        assert ENGINE.analyze_clauses([]).fields == []

    def test_clause_without_value(self):
        doc = ENGINE.analyze_clauses([view("c1", "JURISDICTION", "this agreement is governed by the courts of mumbai.")])
        assert doc.fields == []                      # nothing financial, no crash


# --------------------------------------------------------------------------- #
# Frozen legacy financial engine untouched
# --------------------------------------------------------------------------- #


class TestLegacyUntouched:
    def test_legacy_financial_extractor_still_works(self):
        from crawler.financial.engine import FinancialExtractor

        res = FinancialExtractor().extract_from_pages([{"page_number": 1, "text": "Interest Rate: 12.5%"}])
        assert any(r["field_name"] == "interest_rate" for r in res)


# --------------------------------------------------------------------------- #
# Audit fixes: H1, M1, M2, M3, M4
# --------------------------------------------------------------------------- #


class TestH1MagnitudeBoundaries:
    def setup_method(self):
        self.n = ValueNormalizer()

    @pytest.mark.parametrize("text,expected", [
        ("5 cr", 50_000_000), ("5 crore", 50_000_000), ("5 lakh", 500_000),
        ("5 lac", 500_000), ("5 mn", 5_000_000), ("5 bn", 5_000_000_000), ("5cr", 50_000_000),
    ])
    def test_standalone_magnitude_matches(self, text, expected):
        assert self.n.currency(text, require_indicator=False).value == expected

    @pytest.mark.parametrize("text,expected", [
        ("Rs. 5,00,000 credit limit", 500_000),     # "cr" in "credit" must NOT be crore
        ("a credit facility of Rs 10,000", 10_000),
        ("5 kg", 5), ("5 km", 5), ("5 credit", 5),  # k/cr inside words must not multiply
    ])
    def test_magnitude_does_not_match_inside_words(self, text, expected):
        assert self.n.currency(text, require_indicator=False).value == expected

    def test_credit_limit_not_trillions(self):
        # The headline blocker: ₹5 lakh must never become ₹5 trillion.
        assert self.n.currency("Rs. 5,00,000 credit limit").value == 500_000


class TestM1CurrencyDoesNotStealPercent:
    def test_processing_fee_as_percent(self):
        doc = ENGINE.analyze_clauses([view("c1", "PROCESSING_FEE", "a processing fee of 1% of the loan amount is charged.")])
        pf = [f for f in doc.fields_of(FT.PROCESSING_FEE) if not f.derived]
        assert pf and pf[0].value_kind == ValueKind.PERCENT and pf[0].normalized_value == 1.0
        assert pf[0].unit == "%"

    def test_currency_requires_indicator(self):
        n = ValueNormalizer()
        assert n.currency("1% of loan") is None                  # bare % number → not currency
        assert n.currency("24 months") is None                   # duration → not currency
        assert n.currency("of 5000") is None                     # bare number, no indicator
        assert n.currency("of 5000", require_indicator=False).value == 5000.0
        assert n.currency("rs 5000").value == 5000.0             # symbol indicator
        assert n.currency("5000 rupees").value == 5000.0         # currency word indicator

    def test_currency_only_field_accepts_bare_number(self):
        doc = ENGINE.analyze_clauses([view("c1", "EMI", "emi of 11200.")])
        assert doc.fields_of(FT.EMI_AMOUNT)[0].normalized_value == 11200.0


class TestM4UnknownPreservesType:
    def test_percent_unknown(self):
        doc = ENGINE.analyze_clauses([view("c1", "OTHER", "a rebate of 5% may apply in some cases.")])
        u = doc.fields_of(FT.UNKNOWN)
        assert u and u[0].value_kind == ValueKind.PERCENT and u[0].unit == "%"

    def test_currency_unknown(self):
        doc = ENGINE.analyze_clauses([view("c1", "OTHER", "an amount of rs. 9,999 is referenced.")])
        u = doc.fields_of(FT.UNKNOWN)
        assert u and u[0].value_kind == ValueKind.CURRENCY


class TestM2RelationshipsComplete:
    def test_all_relationship_types_produced(self):
        doc = ENGINE.analyze_clauses([
            view("c1", "PENAL_INTEREST", "penal interest of 2% per month."),    # derived_from (annualized)
            view("c2", "EMI", "emi of rs 10,000."),                             # calculated_from (total payable)
            view("c3", "REPAYMENT", "number of emis is 24 instalments."),
            view("c4", "INTEREST", "loan amount of rs 2,00,000."),
            view("c5", "INTEREST", "rate of interest is 12% per annum."),       # derived_from (EAR)
            view("c6", "INTEREST", "rate of interest is 15% per annum."),       # conflicts_with
            view("c7", "PROCESSING_FEE", "processing fee of rs. 5,000."),       # duplicate → validated_against
            view("c8", "PROCESSING_FEE", "processing fee of rs. 5,000."),
        ], document_type="KFS", reference="kfs.pdf")
        produced = {r.type for f in doc.fields for r in f.relationships}
        assert produced == set(FinancialRelationshipType)        # all five present

    def test_disclosed_in_targets_document(self):
        doc = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 12% per annum.")], reference="kfs.pdf")
        rels = [r for f in doc.fields for r in f.relationships if r.type == FinancialRelationshipType.DISCLOSED_IN]
        assert rels and rels[0].target_field_id == "kfs.pdf"

    def test_annualized_uses_derived_from(self):
        doc = ENGINE.analyze_clauses([view("c1", "PENAL_INTEREST", "penal interest of 2% per month.")])
        annual = [f for f in doc.fields_of(FT.PENAL_INTEREST) if f.derived]
        assert annual and any(r.type == FinancialRelationshipType.DERIVED_FROM for r in annual[0].relationships)


class TestM3MandatoryAwareMissing:
    def test_no_cross_type_false_positive(self):
        # A Sanction Letter does not mandate processing-fee detail of a KFS; absence
        # of a non-mandatory field must NOT be flagged.
        sl = ENGINE.analyze_clauses([view("c1", "INTEREST", "loan amount of rs 5,00,000."), view("c2", "EMI", "emi of rs 9,800.")],
                                    document_type="SANCTION_LETTER", reference="sl")
        mitc = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 12% per annum.")],
                                      document_type="MITC", reference="mitc")
        findings = ENGINE.compare([sl, mitc]).findings
        md = [(f.field_type, f.documents) for f in findings if f.kind == "missing_disclosure"]
        assert not any(ft in (FT.LOAN_AMOUNT, FT.EMI_AMOUNT) and "mitc" in docs for ft, docs in md)

    def test_real_missing_disclosure(self):
        # INTEREST_RATE is mandatory for a Sanction Letter, disclosed in MITC, absent in SL.
        sl = ENGINE.analyze_clauses([view("c1", "INTEREST", "loan amount of rs 5,00,000.")],
                                    document_type="SANCTION_LETTER", reference="sl")
        mitc = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 12% per annum.")],
                                      document_type="MITC", reference="mitc")
        findings = ENGINE.compare([sl, mitc]).findings
        assert any(f.kind == "missing_disclosure" and f.field_type == FT.INTEREST_RATE and "sl" in f.documents for f in findings)

    def test_unknown_doctype_has_no_mandatory(self):
        a = ENGINE.analyze_clauses([view("c1", "PROCESSING_FEE", "processing fee of rs. 5,000.")], reference="a")  # UNKNOWN type
        b = ENGINE.analyze_clauses([view("c1", "INTEREST", "rate of interest is 12% per annum.")], reference="b")
        findings = ENGINE.compare([a, b]).findings
        assert not any(f.kind == "missing_disclosure" for f in findings)
