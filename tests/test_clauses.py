from crawler.clauses.detectors import detect_clauses
from crawler.risk.engine import assess_risk


def test_detect_interest():
    text = "The interest rate for this loan is 12% per annum."
    res = detect_clauses(text)
    assert any(r["type"] == "INTEREST_RATE" for r in res)


def test_asset_seizure_is_dangerous():
    text = "On default, the lender may repossess and auction the secured asset."
    clauses = detect_clauses(text)
    risk = assess_risk(clauses)
    assert any(r["type"] == "ASSET_SEIZURE" for r in clauses)
    assert any(r["type"] == "AUCTION" for r in clauses)
    assert risk["level"] == "DANGEROUS"
