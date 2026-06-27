from crawler.risk.engine import assess_risk


def make_clause(t, confidence=1.0, page=None, text=None):
    return {"type": t, "confidence": confidence, "source_page": page, "matched_text": text}


def make_financial(name, value=None, unit=None, confidence=1.0, matched_text=None):
    return {"field_name": name, "value": value, "unit": unit, "confidence": confidence, "matched_text": matched_text}


def test_clause_dangerous_asset_seizure():
    clauses = [make_clause("ASSET_SEIZURE", confidence=1.0)]
    r = assess_risk(clauses)
    assert r["risk_level"] == "DANGEROUS"
    assert r["overall_risk_score"] >= 0.9
    assert any("ASSET_SEIZURE" in f.get("name", "") for f in r["risk_factors"])


def test_financial_penal_interest_high():
    financials = [make_financial("penal_interest", 12.0, "%", confidence=0.9)]
    r = assess_risk([], financials)
    assert r["risk_level"] in {"RISKY", "DANGEROUS"}
    assert any(f["name"] == "penal_interest" for f in r["risk_factors"])


def test_financial_processing_fee_high():
    financials = [make_financial("processing_fee", 15000.0, "INR", confidence=1.0)]
    r = assess_risk([], financials)
    assert r["risk_level"] in {"RISKY", "CAUTION"}
    assert any(f["name"] == "processing_fee" for f in r["risk_factors"])


def test_combined_clause_and_financial():
    clauses = [make_clause("ARBITRATION", confidence=0.9)]
    financials = [make_financial("penal_interest", 8.0, "%", confidence=1.0)]
    r = assess_risk(clauses, financials)
    # penal interest should push level to at least RISKY or CAUTION
    assert r["risk_level"] in {"CAUTION", "RISKY", "DANGEROUS"}
    assert len(r["risk_factors"]) >= 2
