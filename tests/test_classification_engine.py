"""Tests for the Document Classification Engine.

Coverage: positive cases, negative cases, ambiguous (multi-label) documents,
unknown documents, mixed-language documents, institution detection (text +
profile prior + specialization override), product detection with UNKNOWN
fallback, explainability/evidence, versioning, the pluggable classifier
interface, ensemble fusion and batch classification.
"""

from __future__ import annotations

import pytest

from crawler.classification import (
    ClassificationEngine,
    ClassificationResult,
    ClassifierInterface,
    ClassPrediction,
    DocumentSignals,
    Evidence,
    RuleBasedClassifier,
    get_default_engine,
)
from crawler.classification.result import (
    UNKNOWN_DOCUMENT,
    UNKNOWN_INSTITUTION,
    UNKNOWN_PRODUCT,
)
from crawler.classification.version import RULESET_VERSION, SCHEMA_VERSION


@pytest.fixture(scope="module")
def engine() -> ClassificationEngine:
    return get_default_engine()


# --------------------------------------------------------------------------- #
# Document type — positive cases
# --------------------------------------------------------------------------- #


class TestDocumentTypePositive:
    def test_kfs_from_filename_and_text(self, engine):
        r = engine.classify(
            DocumentSignals(
                text="This Key Facts Statement sets out the annual percentage rate.",
                filename="kfs-personal-loan.pdf",
            )
        )
        assert r.document_type.label == "KFS"
        assert r.document_type.confidence >= 0.5

    def test_mitc(self, engine):
        r = engine.classify(
            DocumentSignals(text="Most Important Terms and Conditions for this loan.")
        )
        assert r.document_type.label == "MITC"

    def test_loan_agreement(self, engine):
        r = engine.classify(DocumentSignals(text="This Loan Agreement is made between the parties."))
        assert r.document_type.label == "LOAN_AGREEMENT"

    def test_sanction_letter(self, engine):
        r = engine.classify(
            DocumentSignals(
                title="Loan Sanction Letter",
                text="We are pleased to inform you of the sanctioned amount of Rs 5,00,000.",
            )
        )
        assert r.document_type.label == "SANCTION_LETTER"

    def test_welcome_letter(self, engine):
        r = engine.classify(DocumentSignals(text="Welcome letter: welcome aboard to our family."))
        assert r.document_type.label == "WELCOME_LETTER"

    def test_loan_application(self, engine):
        r = engine.classify(
            DocumentSignals(filename="loan-application-form.pdf", text="Loan application form.")
        )
        assert r.document_type.label == "LOAN_APPLICATION"

    def test_interest_rate_circular(self, engine):
        r = engine.classify(
            DocumentSignals(text="Interest Rate Circular: the revised MCLR is effective today.")
        )
        assert r.document_type.label == "INTEREST_RATE_CIRCULAR"

    def test_recovery_notice(self, engine):
        r = engine.classify(DocumentSignals(text="This is a loan recovery notice to the borrower."))
        assert r.document_type.label == "RECOVERY_NOTICE"

    def test_demand_notice_sarfaesi(self, engine):
        r = engine.classify(
            DocumentSignals(text="Demand notice under SARFAESI section 13(2) is hereby issued.")
        )
        assert r.document_type.label == "DEMAND_NOTICE"

    def test_noc_closure_letter(self, engine):
        r = engine.classify(
            DocumentSignals(text="No Objection Certificate confirming the loan closure and no dues.")
        )
        assert r.document_type.label == "NOC_CLOSURE_LETTER"

    def test_foreclosure_letter(self, engine):
        r = engine.classify(
            DocumentSignals(filename="foreclosure-statement.pdf", text="Foreclosure of loan.")
        )
        assert r.document_type.label == "FORECLOSURE_LETTER"

    def test_insurance_document(self, engine):
        r = engine.classify(
            DocumentSignals(text="Insurance policy: the sum assured is payable to the policyholder.")
        )
        assert r.document_type.label == "INSURANCE_DOCUMENT"

    def test_rbi_circular(self, engine):
        r = engine.classify(
            DocumentSignals(text="Reserve Bank of India master direction on digital lending.")
        )
        assert r.document_type.label == "RBI_CIRCULAR"

    def test_faq(self, engine):
        r = engine.classify(DocumentSignals(text="Frequently Asked Questions about home loans."))
        assert r.document_type.label == "FAQ"

    def test_product_brochure(self, engine):
        r = engine.classify(
            DocumentSignals(filename="home-loan-brochure.pdf", text="Product brochure: features and benefits.")
        )
        assert r.document_type.label == "PRODUCT_BROCHURE"

    def test_all_seventeen_required_types_are_supported(self):
        from crawler.classification.rules import DOC_TYPE_RULES

        required = {
            "KFS",
            "MITC",
            "LOAN_AGREEMENT",
            "SANCTION_LETTER",
            "WELCOME_LETTER",
            "LOAN_APPLICATION",
            "SCHEDULE_OF_CHARGES",
            "INTEREST_RATE_CIRCULAR",
            "RECOVERY_NOTICE",
            "DEMAND_NOTICE",
            "NOC_CLOSURE_LETTER",
            "FORECLOSURE_LETTER",
            "INSURANCE_DOCUMENT",
            "RBI_CIRCULAR",
            "FAQ",
            "PRODUCT_BROCHURE",
        }
        assert required.issubset(set(DOC_TYPE_RULES))


# --------------------------------------------------------------------------- #
# Document type — negative / unknown / ambiguous / mixed-language
# --------------------------------------------------------------------------- #


class TestDocumentTypeEdgeCases:
    def test_unknown_when_nothing_matches(self, engine):
        r = engine.classify(DocumentSignals(text="Welcome to our homepage. Generic content only."))
        assert r.document_type.label == UNKNOWN_DOCUMENT
        assert r.document_type.confidence == 0.0
        assert "No document type rule" in r.document_type.reasoning

    def test_empty_signals_are_unknown_everywhere(self, engine):
        r = engine.classify(DocumentSignals())
        assert r.document_type.label == UNKNOWN_DOCUMENT
        assert r.institution.label == UNKNOWN_INSTITUTION
        assert r.product.label == UNKNOWN_PRODUCT

    def test_ambiguous_document_is_multi_label(self, engine):
        r = engine.classify(
            DocumentSignals(
                text=(
                    "This Loan Agreement includes the Schedule of Charges and the "
                    "Most Important Terms and Conditions (MITC)."
                )
            )
        )
        labels = set(r.document_type_labels)
        assert "LOAN_AGREEMENT" in labels
        assert "SCHEDULE_OF_CHARGES" in labels
        assert "MITC" in labels
        assert len(r.document_types) >= 3

    def test_multi_label_is_ranked_by_confidence(self, engine):
        r = engine.classify(
            DocumentSignals(
                filename="kfs.pdf",  # strong KFS signal
                text="Key Facts Statement. Also mentions terms and conditions once.",
            )
        )
        confidences = [p.confidence for p in r.document_types]
        assert confidences == sorted(confidences, reverse=True)
        assert r.document_type.label == "KFS"

    def test_mixed_language_document_still_detects_english_keyword(self, engine):
        # Hindi (Devanagari) body with an embedded English document marker.
        text = "ऋण समझौता और शुल्क अनुसूची। Key Facts Statement for personal loan. ब्याज दर।"
        r = engine.classify(DocumentSignals(text=text, language="hi"))
        assert "KFS" in r.document_type_labels


# --------------------------------------------------------------------------- #
# Institution detection
# --------------------------------------------------------------------------- #


class TestInstitutionDetection:
    def test_rbi_from_text(self, engine):
        r = engine.classify(DocumentSignals(text="Issued by the Reserve Bank of India."))
        assert r.institution.label == "RBI"

    def test_nhb_from_text(self, engine):
        r = engine.classify(DocumentSignals(text="The National Housing Bank refinance scheme."))
        assert r.institution.label == "NHB"

    def test_insurance_company_from_text(self, engine):
        r = engine.classify(
            DocumentSignals(text="The policyholder's sum assured under this insurance policy.")
        )
        assert r.institution.label == "Insurance Company"

    def test_nbfc_from_text(self, engine):
        r = engine.classify(
            DocumentSignals(text="The company is registered as an NBFC with the regulator.")
        )
        assert r.institution.label == "NBFC"

    def test_bank_from_profile_prior(self, engine):
        # Neutral text, but registry says the issuer is a bank.
        r = engine.classify(
            DocumentSignals(text="General loan information.", institution_type="bank")
        )
        assert r.institution.label == "Bank"
        assert abs(r.institution.confidence - 0.80) < 1e-6
        assert "institution_profile" in r.institution.source_signals

    def test_small_finance_bank_profile_maps_to_bank(self, engine):
        r = engine.classify(
            DocumentSignals(text="Loan details.", institution_type="small_finance_bank")
        )
        assert r.institution.label == "Bank"

    def test_digital_lender_profile_maps_to_nbfc(self, engine):
        r = engine.classify(
            DocumentSignals(text="Loan details.", institution_type="digital_lender")
        )
        assert r.institution.label == "NBFC"

    def test_specialized_text_overrides_profile_prior(self, engine):
        # Registry says bank, but the text clearly is an RBI circular.
        r = engine.classify(
            DocumentSignals(
                text="Reserve Bank of India circular. RBI master direction.",
                institution_type="bank",
            )
        )
        assert r.institution.label == "RBI"

    def test_unknown_institution(self, engine):
        r = engine.classify(DocumentSignals(text="A document with no issuer cues."))
        assert r.institution.label == UNKNOWN_INSTITUTION


# --------------------------------------------------------------------------- #
# Product detection
# --------------------------------------------------------------------------- #


class TestProductDetection:
    def test_home_loan(self, engine):
        r = engine.classify(DocumentSignals(text="This home loan / housing loan agreement."))
        assert r.product.label == "Home Loan"

    def test_gold_loan(self, engine):
        r = engine.classify(DocumentSignals(text="Loan against gold jewellery — a gold loan."))
        assert r.product.label == "Gold Loan"

    def test_lap(self, engine):
        r = engine.classify(DocumentSignals(text="A loan against property (LAP) facility."))
        assert r.product.label == "Loan Against Property"

    def test_consumer_durable_loan(self, engine):
        r = engine.classify(
            DocumentSignals(text="A consumer durable loan to finance home appliances.")
        )
        assert r.product.label == "Consumer Durable Loan"

    def test_product_unknown_fallback(self, engine):
        r = engine.classify(DocumentSignals(text="A generic notice with no product mentioned."))
        assert r.product.label == UNKNOWN_PRODUCT

    def test_product_multi_label(self, engine):
        r = engine.classify(
            DocumentSignals(text="Compare our home loan and personal loan offerings today.")
        )
        labels = {p.label for p in r.products}
        assert {"Home Loan", "Personal Loan"} <= labels


# --------------------------------------------------------------------------- #
# Explainability / evidence
# --------------------------------------------------------------------------- #


class TestExplainability:
    def test_evidence_records_signal_rule_and_text(self, engine):
        r = engine.classify(
            DocumentSignals(text="Key Facts Statement", filename="kfs-home-loan.pdf")
        )
        pred = r.document_type
        assert pred.evidence  # non-empty
        for ev in pred.evidence:
            assert isinstance(ev, Evidence)
            assert ev.signal
            assert ev.rule  # e.g. 'keyword:...', 'pattern:...', 'url_hint:...'
            assert ev.matched_text
        # Multiple independent signals contributed.
        assert {"filename", "text"} <= set(pred.source_signals)
        assert any(r_.startswith(("keyword:", "pattern:", "url_hint:")) for r_ in pred.matched_rules)

    def test_reasoning_is_human_readable(self, engine):
        r = engine.classify(DocumentSignals(text="Reserve Bank of India circular"))
        assert "Predicted" in r.document_type.reasoning
        assert "confidence" in r.document_type.reasoning

    def test_multi_signal_boost_raises_confidence(self, engine):
        single = engine.classify(DocumentSignals(text="Key Facts Statement"))
        multi = engine.classify(
            DocumentSignals(text="Key Facts Statement", filename="kfs.pdf", title="Key Facts Statement")
        )
        assert multi.document_type.confidence > single.document_type.confidence

    def test_as_dict_round_trips_all_fields(self, engine):
        r = engine.classify(DocumentSignals(text="Key Facts Statement", institution_type="bank"))
        d = r.as_dict()
        assert d["schema_version"] == SCHEMA_VERSION
        assert d["ruleset_version"] == RULESET_VERSION
        assert d["document_type"]["label"] == "KFS"
        assert "evidence" in d["document_type"]
        assert "document_types" in d  # multi-label list
        assert "institution" in d and "product" in d
        assert d["document_type"]["source_signals"]


# --------------------------------------------------------------------------- #
# Versioning
# --------------------------------------------------------------------------- #


class TestVersioning:
    def test_result_carries_versions(self, engine):
        r = engine.classify(DocumentSignals(text="Loan Agreement"))
        assert r.schema_version == SCHEMA_VERSION
        assert r.ruleset_version == RULESET_VERSION

    def test_classifier_name_recorded(self, engine):
        r = engine.classify(DocumentSignals(text="Loan Agreement"))
        assert r.classifier == "rule_based"


# --------------------------------------------------------------------------- #
# Pluggable interface, ensemble fusion, batch
# --------------------------------------------------------------------------- #


class _FakeLLMClassifier(ClassifierInterface):
    """A stand-in for a future LLM classifier, proving the interface is stable."""

    name = "fake_llm"
    version = "9.9"

    def __init__(self, label="LOAN_AGREEMENT", confidence=0.97):
        self._label = label
        self._confidence = confidence

    def classify(self, signals: DocumentSignals) -> ClassificationResult:
        pred = ClassPrediction(
            label=self._label,
            confidence=self._confidence,
            evidence=(Evidence("text", "model:fake_llm", "synthetic"),),
            reasoning="fake llm says so",
        )
        return ClassificationResult(
            document_types=(pred,),
            institutions=(ClassPrediction("Bank", 0.91),),
            products=(ClassPrediction("Home Loan", 0.95),),
            classifier=self.name,
        )


class TestPluggableEngine:
    def test_rule_engine_can_be_replaced_wholesale(self):
        engine = ClassificationEngine([_FakeLLMClassifier()])
        r = engine.classify(DocumentSignals(text="anything"))
        assert r.classifier == "fake_llm"
        assert r.document_type.label == "LOAN_AGREEMENT"

    def test_ensemble_picks_highest_confidence_per_taxonomy(self):
        # Rule engine sees nothing classifiable; the LLM is confident.
        engine = ClassificationEngine([RuleBasedClassifier(), _FakeLLMClassifier()])
        r = engine.classify(DocumentSignals(text="no document cues at all here"))
        assert r.document_type.label == "LOAN_AGREEMENT"  # from the LLM
        assert "ensemble" in r.classifier

    def test_ensemble_keeps_rule_engine_when_more_confident(self):
        weak_llm = _FakeLLMClassifier(label="FAQ", confidence=0.10)
        engine = ClassificationEngine([RuleBasedClassifier(), weak_llm])
        r = engine.classify(DocumentSignals(text="Key Facts Statement", filename="kfs.pdf"))
        assert r.document_type.label == "KFS"  # rule engine beat the weak LLM

    def test_engine_requires_at_least_one_classifier(self):
        with pytest.raises(ValueError):
            ClassificationEngine([])

    def test_classify_batch(self, engine):
        signals = [
            DocumentSignals(text="Key Facts Statement"),
            DocumentSignals(text="Reserve Bank of India circular"),
            DocumentSignals(text="nothing here"),
        ]
        results = engine.classify_batch(signals)
        assert len(results) == 3
        assert results[0].document_type.label == "KFS"
        assert results[1].document_type.label == "RBI_CIRCULAR"
        assert results[2].document_type.label == UNKNOWN_DOCUMENT

    def test_classify_batch_empty(self, engine):
        assert engine.classify_batch([]) == []

    def test_interface_default_batch(self):
        clf = RuleBasedClassifier()
        out = clf.classify_batch([DocumentSignals(text="Loan Agreement")])
        assert len(out) == 1
        assert out[0].document_type.label == "LOAN_AGREEMENT"


# --------------------------------------------------------------------------- #
# Signals helpers
# --------------------------------------------------------------------------- #


class TestDocumentSignals:
    def test_effective_filename_from_url(self):
        s = DocumentSignals(url="https://x.com/docs/sanction-letter.pdf")
        assert s.effective_filename() == "sanction-letter.pdf"

    def test_from_item_builds_signals(self):
        item = {"pdf": "https://x.com/a.pdf", "title": "Home Loan KFS", "source": "https://x.com"}
        s = DocumentSignals.from_item(item, text="body", institution_type="nbfc")
        assert s.url == "https://x.com/a.pdf"
        assert s.title == "Home Loan KFS"
        assert s.institution_type == "nbfc"
        assert s.metadata.get("source") == "https://x.com"
