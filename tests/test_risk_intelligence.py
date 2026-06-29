"""Comprehensive tests for the Risk Intelligence Engine (requirement 13).

Covers the risk taxonomy and triggers, explainability, aggregation, cross-document
comparison, borrower summary, validation, pluggability, config caching, never-crash
behaviour and the Clause+Financial integration.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from crawler.clauses.intelligence import ClauseIntelligenceEngine
from crawler.financial.intelligence import FinancialIntelligenceEngine
from crawler.risk.intelligence import (
    ClauseRef,
    DefaultRiskValidator,
    Risk,
    RiskAnalyzer,
    RiskEvidence,
    RiskIntelligenceEngine,
    RiskInput,
    RiskLevel,
    RiskType,
    RuleBasedRiskAnalyzer,
    WeightedRiskAggregator,
    get_default_engine,
    load_risk_rules,
    load_risk_weights,
)

ENGINE = RiskIntelligenceEngine()


# --------------------------------------------------------------------------- #
# Stub builders (structured documents, duck-typed)
# --------------------------------------------------------------------------- #


def clause(cid, ctype, conf=1.0, page=1):
    return SimpleNamespace(clause_id=cid, clause_type=SimpleNamespace(value=ctype), confidence=conf, source_page=page)


def cdoc(clauses=(), missing=(), contradictions=(), doctype="KFS", ref="doc"):
    return SimpleNamespace(
        clauses=list(clauses),
        missing_mandatory=[SimpleNamespace(clause_type=SimpleNamespace(value=m)) for m in missing],
        contradictions=list(contradictions),
        document_type=doctype,
        document_reference=ref,
    )


def field(fid, ftype, value=None, annualized=None, conf=1.0, derived=False):
    return SimpleNamespace(field_id=fid, field_type=SimpleNamespace(value=ftype), normalized_value=value,
                           annualized_value=annualized, confidence=conf, derived=derived, source_clause="", source_page=1)


def fdoc(fields=(), validations=(), doctype="KFS", ref="doc"):
    return SimpleNamespace(fields=list(fields), validations=[SimpleNamespace(kind=k) for k in validations],
                           document_type=doctype, document_reference=ref)


def risks_of(rdoc):
    return {r.risk_type for r in rdoc.risks}


# --------------------------------------------------------------------------- #
# 1 + 2. Consume structured outputs; risk taxonomy triggers
# --------------------------------------------------------------------------- #


class TestRiskTriggers:
    def test_high_interest(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "INTEREST_RATE", 22.0, 22.0)]))
        hi = [x for x in r.risks if x.risk_type == RiskType.HIGH_INTEREST]
        assert hi and hi[0].severity == RiskLevel.HIGH

    def test_very_high_interest_critical(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "INTEREST_RATE", 35.0, 35.0)]))
        hi = [x for x in r.risks if x.risk_type == RiskType.HIGH_INTEREST]
        assert hi[0].severity == RiskLevel.CRITICAL

    def test_penal_interest_clause_and_high(self):
        r1 = ENGINE.analyze(cdoc([clause("c1", "PENAL_INTEREST")]), None)
        assert RiskType.PENAL_INTEREST in risks_of(r1)
        r2 = ENGINE.analyze(None, fdoc([field("f1", "PENAL_INTEREST", 2.0, 36.0)]))
        penal = [x for x in r2.risks if x.risk_type == RiskType.PENAL_INTEREST]
        assert penal[0].severity == RiskLevel.HIGH

    def test_processing_fee_severity_escalates(self):
        low = ENGINE.analyze(cdoc([clause("c1", "PROCESSING_FEE")]), None)
        assert [x for x in low.risks if x.risk_type == RiskType.PROCESSING_FEE][0].severity == RiskLevel.LOW
        high = ENGINE.analyze(None, fdoc([field("f1", "PROCESSING_FEE", 15000.0)]))
        assert [x for x in high.risks if x.risk_type == RiskType.PROCESSING_FEE][0].severity == RiskLevel.MEDIUM

    @pytest.mark.parametrize("ctype,expected", [
        ("CHARGES", RiskType.HIDDEN_CHARGES),
        ("FORECLOSURE", RiskType.FORECLOSURE_RISK),
        ("PREPAYMENT", RiskType.PREPAYMENT_RESTRICTIONS),
        ("DEFAULT", RiskType.CROSS_DEFAULT),
        ("ARBITRATION", RiskType.ARBITRATION),
        ("JURISDICTION", RiskType.JURISDICTION),
        ("INSURANCE", RiskType.INSURANCE_BUNDLING),
        ("COLLECTION", RiskType.COLLECTION_RISK),
        ("RECOVERY", RiskType.RECOVERY_RISK),
        ("NACH", RiskType.AUTO_DEBIT),
        ("ECS", RiskType.AUTO_DEBIT),
    ])
    def test_clause_triggers(self, ctype, expected):
        assert expected in risks_of(ENGINE.analyze(cdoc([clause("c1", ctype)]), None))

    def test_floating_rate_and_variable_emi(self):
        r = ENGINE.analyze(cdoc([clause("c1", "EMI")]), fdoc([field("f1", "FLOATING_RATE", 9.0, 9.0)]))
        types = risks_of(r)
        assert RiskType.FLOATING_RATE in types and RiskType.VARIABLE_EMI in types

    def test_foreclosure_high_from_financial(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "FORECLOSURE_CHARGES", 4.0, 4.0)]))
        assert [x for x in r.risks if x.risk_type == RiskType.FORECLOSURE_RISK][0].severity == RiskLevel.HIGH

    def test_missing_mandatory_disclosure(self):
        r = ENGINE.analyze(cdoc([clause("c1", "INTEREST")], missing=["EMI", "PROCESSING_FEE"]), None)
        assert RiskType.MISSING_MANDATORY_DISCLOSURE in risks_of(r)

    def test_documentation_risk(self):
        assert RiskType.DOCUMENTATION_RISK in risks_of(ENGINE.analyze(None, fdoc([field("f1", "DOCUMENTATION_CHARGES", 1000.0)])))

    def test_legal_risk_from_contradiction(self):
        r = ENGINE.analyze(cdoc([clause("c1", "INTEREST")], contradictions=["x"]), None)
        assert RiskType.LEGAL_RISK in risks_of(r)

    def test_legal_risk_from_conflicting_financial(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "INTEREST_RATE", 12.0, 12.0)], validations=["conflicting_disclosure"]))
        assert RiskType.LEGAL_RISK in risks_of(r)

    def test_clean_document_is_safe(self):
        r = ENGINE.analyze(cdoc([clause("c1", "JURISDICTION")]), None)
        assert r.risk_level in (RiskLevel.SAFE, RiskLevel.LOW)


# --------------------------------------------------------------------------- #
# 4. Explainability
# --------------------------------------------------------------------------- #


class TestExplainability:
    def test_every_risk_explained(self):
        r = ENGINE.analyze(
            cdoc([clause("c1", "PENAL_INTEREST"), clause("c2", "FORECLOSURE")]),
            fdoc([field("f1", "INTEREST_RATE", 22.0, 22.0)]),
        )
        assert r.risks
        for risk in r.risks:
            assert risk.explanation and risk.reasoning
            assert risk.evidence

    def test_matched_clauses_and_financials(self):
        r = ENGINE.analyze(cdoc([clause("c1", "PENAL_INTEREST")]), fdoc([field("f1", "INTEREST_RATE", 25.0, 25.0)]))
        penal = [x for x in r.risks if x.risk_type == RiskType.PENAL_INTEREST][0]
        assert "c1" in penal.matched_clauses
        hi = [x for x in r.risks if x.risk_type == RiskType.HIGH_INTEREST][0]
        assert "f1" in hi.matched_financials


# --------------------------------------------------------------------------- #
# 6. Aggregation
# --------------------------------------------------------------------------- #


class TestAggregation:
    def test_empty_is_safe(self):
        assert WeightedRiskAggregator().aggregate([]) == (0.0, RiskLevel.SAFE)

    def test_score_increases_with_risk(self):
        score, level = WeightedRiskAggregator().aggregate([
            Risk("r1", RiskType.HIGH_INTEREST, RiskLevel.HIGH, 0.9, "x", "y"),
        ])
        assert score > 0 and level.rank >= RiskLevel.LOW.rank

    def test_critical_floor(self):
        # A single critical risk floors the overall level at least at 'high'.
        _, level = WeightedRiskAggregator().aggregate([
            Risk("r1", RiskType.HIGH_INTEREST, RiskLevel.CRITICAL, 0.2, "x", "y", weight=0.1),
        ])
        assert level.rank >= RiskLevel.HIGH.rank

    def test_level_mapping(self):
        r = ENGINE.analyze(
            cdoc([clause("c1", "RECOVERY"), clause("c2", "DEFAULT")], missing=["EMI"]),
            fdoc([field("f1", "INTEREST_RATE", 30.0, 30.0)]),
        )
        assert r.risk_level == RiskLevel.CRITICAL


# --------------------------------------------------------------------------- #
# 7. Cross-document comparison
# --------------------------------------------------------------------------- #


class TestCrossDocument:
    def test_conflicting_financials(self):
        kfs = ENGINE.analyze(None, fdoc([field("f1", "INTEREST_RATE", 12.0, 12.0)], ref="kfs"), reference="kfs")
        mitc = ENGINE.analyze(None, fdoc([field("f1", "INTEREST_RATE", 15.0, 15.0)], ref="mitc"), reference="mitc")
        comparison = ENGINE.compare([kfs, mitc])
        assert any(f.kind == "conflicting_financial" for f in comparison.findings)
        assert comparison.overall_inconsistency

    def test_missing_disclosure_surfaced(self):
        a = ENGINE.analyze(cdoc([clause("c1", "INTEREST")], missing=["EMI"], ref="a"), None, reference="a")
        b = ENGINE.analyze(cdoc([clause("c1", "INTEREST")], ref="b"), None, reference="b")
        comparison = ENGINE.compare([a, b])
        assert any(f.kind == "missing_disclosure" for f in comparison.findings)

    def test_contradictory_clauses(self):
        a = ENGINE.analyze(cdoc([clause("c1", "INTEREST")], contradictions=["x", "y"], ref="a"), None, reference="a")
        comparison = ENGINE.compare([a, ENGINE.analyze(cdoc([clause("c1", "INTEREST")], ref="b"), None, reference="b")])
        assert any(f.kind == "contradictory_clause" for f in comparison.findings)


# --------------------------------------------------------------------------- #
# 8. Borrower summary
# --------------------------------------------------------------------------- #


class TestSummary:
    def test_summary_fields(self):
        r = ENGINE.analyze(
            cdoc([clause("c1", "RECOVERY"), clause("c2", "ARBITRATION")], missing=["EMI"]),
            fdoc([field("f1", "INTEREST_RATE", 24.0, 24.0)]),
        )
        s = r.summary
        assert s.top_risks
        assert s.recommended_attention                    # has high/critical risks
        assert s.missing_disclosures == ["EMI"]
        assert "Overall risk is" in s.explanation

    def test_summary_safe_when_no_risks(self):
        r = ENGINE.analyze(cdoc([clause("c1", "JURISDICTION")]), None)
        assert isinstance(r.summary.explanation, str)


# --------------------------------------------------------------------------- #
# 9. Validation
# --------------------------------------------------------------------------- #


class TestValidation:
    def test_negative_amount(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "LOAN_AMOUNT", -5000.0)]))
        assert any(v.kind == "negative_amount" for v in r.validations)

    def test_impossible_interest(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "INTEREST_RATE", 150.0, 150.0)]))
        assert any(v.kind == "impossible_interest" for v in r.validations)

    def test_missing_mandatory_values(self):
        r = ENGINE.analyze(cdoc([clause("c1", "INTEREST")], missing=["EMI"]), None)
        assert any(v.kind == "missing_mandatory_values" for v in r.validations)

    def test_duplicate_risk_detected(self):
        data = RiskInput("doc", "KFS", clauses=[ClauseRef("c1", "INTEREST")])
        risks = [Risk("r1", RiskType.HIGH_INTEREST, RiskLevel.HIGH, 0.9, "x", "y"),
                 Risk("r2", RiskType.HIGH_INTEREST, RiskLevel.HIGH, 0.9, "x", "y")]
        findings = DefaultRiskValidator().validate(data, risks)
        assert any(f.kind == "duplicate_risk" for f in findings)

    def test_conflicting_evidence(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "INTEREST_RATE", 12.0, 12.0)], validations=["conflicting_disclosure"]))
        assert any(v.kind == "conflicting_evidence" for v in r.validations)


# --------------------------------------------------------------------------- #
# 10 + 12. Interfaces / pluggability / config
# --------------------------------------------------------------------------- #


class TestArchitecture:
    def test_abstract_analyzer_cannot_instantiate(self):
        with pytest.raises(TypeError):
            RiskAnalyzer()

    def test_custom_analyzer_plugs_in(self):
        class StubAnalyzer(RiskAnalyzer):
            name = "stub"

            def analyze(self, data):
                return [Risk("r1", RiskType.LEGAL_RISK, RiskLevel.HIGH, 0.9, "stub", "stub")]

        engine = RiskIntelligenceEngine(analyzer=StubAnalyzer())
        r = engine.analyze(cdoc([clause("c1", "INTEREST")]), None)
        assert RiskType.LEGAL_RISK in risks_of(r)
        assert r.metadata["analyzer"] == "stub"

    def test_config_cached(self):
        assert load_risk_rules() is load_risk_rules()
        assert load_risk_weights() is load_risk_weights()

    def test_default_engine_cached(self):
        assert get_default_engine() is get_default_engine()


# --------------------------------------------------------------------------- #
# 11. Never crash
# --------------------------------------------------------------------------- #


class TestNeverCrash:
    def test_none_inputs(self):
        r = ENGINE.analyze(None, None)
        assert r.risks == [] and r.risk_level == RiskLevel.SAFE

    def test_malformed_documents(self):
        broken = SimpleNamespace(clauses="not-a-list", missing_mandatory=None, contradictions=None)
        r = ENGINE.analyze(broken, SimpleNamespace(fields=123))
        assert isinstance(r.risks, list)

    def test_empty_documents(self):
        r = ENGINE.analyze(cdoc([]), fdoc([]))
        assert isinstance(r.risks, list)

    def test_compare_handles_empty(self):
        assert ENGINE.compare([]).findings == []


# --------------------------------------------------------------------------- #
# 3. Output model serialization
# --------------------------------------------------------------------------- #


class TestOutputModel:
    def test_serializable(self):
        r = ENGINE.analyze(cdoc([clause("c1", "RECOVERY")]), fdoc([field("f1", "INTEREST_RATE", 22.0, 22.0)]))
        payload = json.dumps(r.to_dict())
        assert '"risks"' in payload and '"risk_level"' in payload and '"summary"' in payload


# --------------------------------------------------------------------------- #
# Integration with the real Clause + Financial engines
# --------------------------------------------------------------------------- #


class TestIntegration:
    def test_end_to_end(self):
        kfs = """KEY FACTS STATEMENT
1. Interest Rate
The rate of interest is 24% per annum.
2. Penal Interest
Penal charges of 3% per month apply.
3. Recovery
On default the lender may initiate recovery proceedings.
"""
        cd = ClauseIntelligenceEngine().analyze_text(kfs, document_type="KFS", reference="kfs.pdf")
        fd = FinancialIntelligenceEngine().analyze(cd)
        rd = RiskIntelligenceEngine().analyze(cd, fd, document_type="KFS", reference="kfs.pdf")
        types = risks_of(rd)
        assert RiskType.HIGH_INTEREST in types
        assert RiskType.PENAL_INTEREST in types
        assert RiskType.RECOVERY_RISK in types
        assert rd.risk_level.rank >= RiskLevel.HIGH.rank


# --------------------------------------------------------------------------- #
# Frozen legacy risk engine untouched
# --------------------------------------------------------------------------- #


class TestLegacyUntouched:
    def test_legacy_assess_risk_still_works(self):
        from crawler.risk.engine import assess_risk

        result = assess_risk([{"type": "ASSET_SEIZURE", "confidence": 1.0}])
        assert result["risk_level"] == "DANGEROUS"


# --------------------------------------------------------------------------- #
# Audit fix L4 — impossible_interest must ignore derived fields (e.g. EAR)
# --------------------------------------------------------------------------- #


def _has_impossible(rdoc):
    return any(v.kind == "impossible_interest" for v in rdoc.validations)


class TestL4DerivedEarNotImpossible:
    def test_disclosed_90_with_derived_ear_138_not_impossible(self):
        # 90% disclosed interest (≤100) → derived EAR ≈ 138% (>100) must NOT flag.
        r = ENGINE.analyze(None, fdoc([
            field("f1", "INTEREST_RATE", 90.0, 90.0),
            field("f2", "EFFECTIVE_INTEREST_RATE", 138.0, None, derived=True),
        ]))
        assert not _has_impossible(r)

    def test_end_to_end_90_percent_no_impossible(self):
        # Real Clause → Financial (produces a derived EAR > 100) → Risk.
        cd = ClauseIntelligenceEngine().analyze_text(
            "1. Interest Rate\nThe rate of interest is 90% per annum.", document_type="KFS", reference="k")
        fd = FinancialIntelligenceEngine().analyze(cd)
        ear = [f for f in fd.fields if f.field_type.value == "EFFECTIVE_INTEREST_RATE"]
        assert ear and ear[0].normalized_value > 100 and ear[0].derived   # the derived EAR truly exceeds 100%
        rd = ENGINE.analyze(cd, fd, document_type="KFS", reference="k")
        assert not _has_impossible(rd)

    def test_disclosed_interest_150_is_impossible(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "INTEREST_RATE", 150.0, 150.0)]))
        assert _has_impossible(r)

    def test_disclosed_penal_180_is_impossible(self):
        r = ENGINE.analyze(None, fdoc([field("f1", "PENAL_INTEREST", 180.0, 180.0)]))
        assert _has_impossible(r)

    def test_derived_annualized_penalty_over_100_not_impossible(self):
        # A derived annualized penalty value alone must not raise the finding.
        r = ENGINE.analyze(None, fdoc([field("f1", "PENAL_INTEREST", 180.0, 180.0, derived=True)]))
        assert not _has_impossible(r)

    def test_effective_interest_rate_excluded_even_if_not_derived(self):
        # EAR is excluded from the disclosed-rate set regardless of the derived flag.
        r = ENGINE.analyze(None, fdoc([field("f1", "EFFECTIVE_INTEREST_RATE", 138.0, 138.0)]))
        assert not _has_impossible(r)
