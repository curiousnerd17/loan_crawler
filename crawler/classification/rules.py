"""Rule tables for the rule-based classifier.

This module is the single place where the document-type, institution and product
vocabularies live. It **reuses** the rule tables that already shipped in
:mod:`crawler.document_detector` (``DOCUMENT_RULES``) and
:mod:`crawler.classifier` (``PRODUCT_KEYWORDS``) as its baseline so there is no
duplicated source of truth for the overlapping categories, then extends them with
the additional document types, the institution taxonomy and the product additions
required by the classification engine.

Each rule is a :class:`TypeRule` holding:

* ``label``     — human-readable name used in reasoning strings.
* ``keywords``  — exact phrases (matched on word boundaries, case-insensitive).
* ``patterns``  — pre-compiled regexes for stronger/looser textual matches.
* ``url_hints`` — substrings looked for directly in the URL / filename.

Bumping any of these tables should be accompanied by a bump of
:data:`crawler.classification.version.RULESET_VERSION`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from crawler.classifier import PRODUCT_KEYWORDS as _BASE_PRODUCT_KEYWORDS
from crawler.document_detector import DOCUMENT_RULES as _BASE_DOC_RULES

from .signals import normalize_text


@dataclass(frozen=True)
class TypeRule:
    """A single classification rule for one label."""

    label: str
    keywords: tuple[tuple[str, str], ...] = ()  # (original, normalized)
    patterns: tuple[re.Pattern[str], ...] = ()
    url_hints: tuple[str, ...] = ()


def _rule(
    label: str,
    *,
    keywords: tuple[str, ...] = (),
    patterns: tuple[str, ...] = (),
    url_hints: tuple[str, ...] = (),
) -> TypeRule:
    return TypeRule(
        label=label,
        keywords=tuple((k, normalize_text(k)) for k in keywords),
        patterns=tuple(re.compile(p) for p in patterns),
        url_hints=tuple(url_hints),
    )


# --------------------------------------------------------------------------- #
# Document types
# --------------------------------------------------------------------------- #

# Human labels + URL hints for the 10 baseline types reused from document_detector.
_BASE_DOC_LABELS: dict[str, tuple[str, tuple[str, ...]]] = {
    "KFS": ("Key Facts Statement (KFS)", ("kfs", "key-fact", "keyfact", "key fact")),
    "MITC": ("Most Important Terms & Conditions (MITC)", ("mitc", "most-important")),
    "LOAN_AGREEMENT": ("Loan Agreement", ("loan-agreement", "facility-agreement", "loanagreement")),
    "SCHEDULE_OF_CHARGES": ("Schedule of Charges", ("schedule-of-charges", "charges", "tariff", "fees")),
    "FAIR_PRACTICES_CODE": ("Fair Practices Code", ("fair-practice", "fpc", "fair-practices")),
    "RECOVERY_POLICY": ("Recovery Policy", ("recovery-policy", "collection-policy")),
    "DIGITAL_LENDING_DISCLOSURE": ("Digital Lending Disclosure", ("digital-lending", "dlg")),
    "GRIEVANCE_REDRESSAL_POLICY": ("Grievance Redressal Policy", ("grievance", "redressal")),
    "PRIVACY_POLICY": ("Privacy Policy", ("privacy",)),
    "TERMS_AND_CONDITIONS": ("Terms & Conditions", ("terms-and-conditions", "tnc", "terms")),
}


def _baseline_doc_rules() -> dict[str, TypeRule]:
    rules: dict[str, TypeRule] = {}
    for key, spec in _BASE_DOC_RULES.items():
        label, url_hints = _BASE_DOC_LABELS.get(key, (key.replace("_", " ").title(), ()))
        rules[key] = _rule(
            label,
            keywords=tuple(spec.get("keywords", ())),
            patterns=tuple(spec.get("patterns", ())),
            url_hints=url_hints,
        )
    return rules


# 12 additional document types required by the classification engine.
_EXTRA_DOC_RULES: dict[str, TypeRule] = {
    "SANCTION_LETTER": _rule(
        "Sanction Letter",
        keywords=(
            "sanction letter",
            "loan sanction",
            "letter of sanction",
            "sanction of loan",
            "sanctioned amount",
            "sanction advice",
        ),
        patterns=(
            r"\bsanction(?:ed)?\s+(?:letter|advice|amount|of\s+loan)\b",
            r"\bletter\s+of\s+sanction\b",
        ),
        url_hints=("sanction",),
    ),
    "WELCOME_LETTER": _rule(
        "Welcome Letter",
        keywords=("welcome letter", "welcome kit", "welcome aboard", "welcome on board"),
        patterns=(r"\bwelcome\s+(?:letter|kit|aboard|on\s+board)\b",),
        url_hints=("welcome",),
    ),
    "LOAN_APPLICATION": _rule(
        "Loan Application",
        keywords=(
            "loan application",
            "application form",
            "credit application",
            "application for loan",
            "applicant details",
        ),
        patterns=(
            r"\bloan\s+application(?:\s+form)?\b",
            r"\bapplication\s+for\s+(?:loan|credit)\b",
        ),
        url_hints=("application", "apply", "loan-application"),
    ),
    "INTEREST_RATE_CIRCULAR": _rule(
        "Interest Rate Circular",
        keywords=(
            "interest rate circular",
            "rate of interest",
            "revised interest rate",
            "benchmark lending rate",
            "interest rate policy",
            "mclr",
            "repo linked lending rate",
        ),
        patterns=(
            r"\binterest\s+rate\s+(?:circular|policy)\b",
            r"\b(?:revised|benchmark)\s+(?:lending\s+)?(?:interest\s+)?rate\b",
            r"\bmclr\b",
            r"\brepo[-\s]?linked\s+lending\s+rate\b",
        ),
        url_hints=("interest-rate", "mclr", "rate-circular", "roi"),
    ),
    "RECOVERY_NOTICE": _rule(
        "Recovery Notice",
        keywords=(
            "recovery notice",
            "loan recovery notice",
            "notice for recovery",
            "notice of recovery",
        ),
        patterns=(r"\brecovery\s+notice\b", r"\bnotice\s+(?:for|of)\s+recovery\b"),
        url_hints=("recovery-notice", "recovery_notice"),
    ),
    "DEMAND_NOTICE": _rule(
        "Demand Notice",
        keywords=(
            "demand notice",
            "notice of demand",
            "demand for payment",
            "recall notice",
            "sarfaesi",
            "section 13(2)",
        ),
        patterns=(
            r"\bdemand\s+notice\b",
            r"\bnotice\s+of\s+demand\b",
            r"\bsarfaesi\b",
            r"\bsection\s+13\s*\(\s*2\s*\)",
        ),
        url_hints=("demand-notice", "demand_notice", "sarfaesi"),
    ),
    "NOC_CLOSURE_LETTER": _rule(
        "NOC / Closure Letter",
        keywords=(
            "no objection certificate",
            "no dues certificate",
            "loan closure",
            "account closure",
            "closure letter",
            "noc",
        ),
        patterns=(
            r"\bno\s+objection\s+certificate\b",
            r"\bno\s+dues\s+certificate\b",
            r"\b(?:loan|account)\s+closure\b",
            r"\bclosure\s+letter\b",
            r"\bnoc\b",
        ),
        url_hints=("noc", "closure", "no-dues", "no-objection"),
    ),
    "FORECLOSURE_LETTER": _rule(
        "Foreclosure Letter",
        keywords=(
            "foreclosure letter",
            "foreclosure statement",
            "foreclosure of loan",
            "pre closure",
            "preclosure",
            "prepayment of loan",
        ),
        patterns=(r"\bfore\s*closure\b", r"\bpre[-\s]?closure\b"),
        url_hints=("foreclosure", "preclosure", "pre-closure"),
    ),
    "INSURANCE_DOCUMENT": _rule(
        "Insurance Document",
        keywords=(
            "insurance policy",
            "policy document",
            "certificate of insurance",
            "sum assured",
            "policyholder",
            "premium payable",
            "life insurance",
            "general insurance",
        ),
        patterns=(
            r"\binsurance\s+(?:policy|document|certificate)\b",
            r"\bsum\s+assured\b",
            r"\bpolicyholder\b",
        ),
        url_hints=("insurance", "policy", "irda"),
    ),
    "RBI_CIRCULAR": _rule(
        "RBI Circular",
        keywords=(
            "reserve bank of india",
            "rbi circular",
            "master direction",
            "master circular",
            "rbi notification",
        ),
        patterns=(
            r"\breserve\s+bank\s+of\s+india\b",
            r"\bmaster\s+(?:direction|circular)\b",
            r"\brbi\s+circular\b",
            r"\brbi\s*/\s*\d",
        ),
        url_hints=("rbi", "master-direction", "notification", "circular"),
    ),
    "FAQ": _rule(
        "FAQ",
        keywords=("frequently asked questions", "faq", "faqs", "questions and answers"),
        patterns=(r"\bfrequently\s+asked\s+questions\b", r"\bfaqs?\b"),
        url_hints=("faq", "faqs"),
    ),
    "PRODUCT_BROCHURE": _rule(
        "Product Brochure",
        keywords=(
            "product brochure",
            "brochure",
            "product features",
            "features and benefits",
            "why choose",
            "eligibility criteria",
        ),
        patterns=(r"\bbrochure\b", r"\bfeatures?\s+(?:and|&)\s+benefits\b"),
        url_hints=("brochure",),
    ),
}

DOC_TYPE_RULES: dict[str, TypeRule] = {**_baseline_doc_rules(), **_EXTRA_DOC_RULES}


# --------------------------------------------------------------------------- #
# Institutions
# --------------------------------------------------------------------------- #

INSTITUTION_RULES: dict[str, TypeRule] = {
    "RBI": _rule(
        "Reserve Bank of India",
        keywords=("reserve bank of india", "rbi", "banking regulation act", "master direction"),
        patterns=(r"\breserve\s+bank\s+of\s+india\b", r"\brbi\b"),
        url_hints=("rbi",),
    ),
    "NHB": _rule(
        "National Housing Bank",
        keywords=("national housing bank", "nhb", "housing finance companies"),
        patterns=(r"\bnational\s+housing\s+bank\b", r"\bnhb\b"),
        url_hints=("nhb",),
    ),
    "Insurance Company": _rule(
        "Insurance Company",
        keywords=(
            "insurance company",
            "insurance corporation",
            "life insurance",
            "general insurance",
            "irdai",
            "policyholder",
            "sum assured",
        ),
        patterns=(
            r"\binsurance\s+(?:company|corporation|co\.?)\b",
            r"\birdai\b",
            r"\bpolicyholder\b",
            r"\bsum\s+assured\b",
        ),
        url_hints=("insurance", "irda"),
    ),
    "Bank": _rule(
        "Bank",
        keywords=(
            "bank limited",
            "banking company",
            "scheduled commercial bank",
            "public sector bank",
            "private sector bank",
            "banking ombudsman",
        ),
        patterns=(
            r"\bbank\s+(?:limited|ltd)\b",
            r"\bscheduled\s+commercial\s+bank\b",
            r"\bbanking\s+company\b",
        ),
        url_hints=(),
    ),
    "NBFC": _rule(
        "NBFC",
        keywords=(
            "nbfc",
            "non banking financial company",
            "non banking finance company",
            "systemically important",
        ),
        patterns=(r"\bnbfc\b", r"\bnon[-\s]?banking\s+financ(?:ial|e)\b"),
        url_hints=("nbfc",),
    ),
}

#: Maps the registry's institution_type (the *institution profile* signal) onto
#: the engine's institution taxonomy. Used as a strong prior, overridable by
#: clear textual evidence of a specialized issuer (RBI / NHB / Insurance).
PROFILE_INSTITUTION_MAP: dict[str, str] = {
    "bank": "Bank",
    "payment_bank": "Bank",
    "small_finance_bank": "Bank",
    "nbfc": "NBFC",
    "digital_lender": "NBFC",
    "housing_finance": "NBFC",
}

#: Institution labels that should win over the profile prior when detected in text.
SPECIALIZED_INSTITUTIONS: frozenset[str] = frozenset({"RBI", "NHB", "Insurance Company"})


# --------------------------------------------------------------------------- #
# Products
# --------------------------------------------------------------------------- #

# Additional product keywords layered on top of the reused PRODUCT_KEYWORDS table.
_EXTRA_PRODUCT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Consumer Durable Loan": (
        "consumer durable loan",
        "consumer durable",
        "durable loan",
        "appliance loan",
        "consumer finance",
    ),
}

# Optional URL hints per product for the filename/url signal.
_PRODUCT_URL_HINTS: dict[str, tuple[str, ...]] = {
    "Personal Loan": ("personal-loan", "personalloan", "pl"),
    "Home Loan": ("home-loan", "homeloan", "housing-loan"),
    "Vehicle Loan": ("vehicle-loan", "car-loan", "auto-loan", "two-wheeler"),
    "Education Loan": ("education-loan", "edu-loan", "student-loan"),
    "Gold Loan": ("gold-loan", "goldloan"),
    "Business Loan": ("business-loan", "working-capital"),
    "Loan Against Property": ("lap", "loan-against-property"),
    "Credit Card": ("credit-card", "creditcard"),
    "Consumer Durable Loan": ("consumer-durable", "durable-loan"),
}


def _build_product_rules() -> dict[str, TypeRule]:
    merged: dict[str, tuple[str, ...]] = {
        label: tuple(kws) for label, kws in _BASE_PRODUCT_KEYWORDS.items()
    }
    for label, kws in _EXTRA_PRODUCT_KEYWORDS.items():
        merged[label] = tuple(dict.fromkeys((*merged.get(label, ()), *kws)))
    rules: dict[str, TypeRule] = {}
    for label, kws in merged.items():
        rules[label] = _rule(label, keywords=kws, url_hints=_PRODUCT_URL_HINTS.get(label, ()))
    return rules


PRODUCT_RULES: dict[str, TypeRule] = _build_product_rules()
