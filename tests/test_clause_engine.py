from crawler.clauses.engine import extract_clauses, ClauseExtractor


def test_extract_from_text_detects_foreclosure():
    text = "This agreement contains a clause allowing foreclosure upon default of the borrower."
    clauses = extract_clauses(text=text)
    assert any(c.get("clause_type") == "FORECLOSURE" for c in clauses)


def test_extract_from_pages_assigns_source_page_and_prepayment():
    pages = [
        {"page_number": 1, "text": "Welcome to the loan agreement."},
        {"page_number": 2, "text": "The borrower may make a prepayment or part-payment at any time."},
    ]
    extractor = ClauseExtractor()
    clauses = extractor.extract_from_pages(pages)
    prepayments = [c for c in clauses if c.get("clause_type") == "PREPAYMENT"]
    assert len(prepayments) >= 1
    assert any(p.get("source_page") == 2 for p in prepayments)


def test_risk_level_mapping_for_foreclosure():
    text = "In case of default the lender can start foreclosure proceedings." 
    clauses = extract_clauses(text=text)
    f = next((c for c in clauses if c.get("clause_type") == "FORECLOSURE"), None)
    assert f is not None
    assert "risk_level" in f
    # known mapping in risk engine has FORECLOSURE -> 'CAUTION'
    assert f.get("risk_level") == "CAUTION"


def test_cross_page_clause_detection():
    # Clause split across pages (hyphenated across page break)
    pages = [
        {"page_number": 1, "text": "This page ends with pre-"},
        {"page_number": 2, "text": "payment is allowed under clause 4."},
    ]
    clauses = extract_clauses(pages=pages)
    assert any(c.get("clause_type") == "PREPAYMENT" for c in clauses)


def test_hyphenated_clause_in_text():
    text = "The lender may initiate fore-\nclosure in case of default."
    clauses = extract_clauses(text=text)
    assert any(c.get("clause_type") == "FORECLOSURE" for c in clauses)


def test_header_footer_noise_is_ignored():
    # repeated header containing the word 'recovery' should not trigger detection
    header = "Company Confidential - recovery department"
    pages = [
        {"page_number": 1, "text": header + "\nBody text no mention here."},
        {"page_number": 2, "text": header + "\nAnother body with no mention."},
        {"page_number": 3, "text": header + "\nStill nothing relevant."},
    ]
    clauses = extract_clauses(pages=pages)
    assert not any(c.get("clause_type") == "RECOVERY" for c in clauses)

    # if one page has a real recovery clause in body, it should be detected
    pages[1]["text"] = header + "\nThe recovery process will be initiated as follows."
    clauses2 = extract_clauses(pages=pages)
    assert any(c.get("clause_type") == "RECOVERY" for c in clauses2)


def test_duplicate_detections_are_deduped():
    pages = [
        {"page_number": 1, "text": "The lender may initiate foreclosure proceedings."},
        {"page_number": 2, "text": "Upon default the lender may initiate foreclosure proceedings."},
    ]
    clauses = extract_clauses(pages=pages)
    fore = [c for c in clauses if c.get("clause_type") == "FORECLOSURE"]
    # deduped, should be a single detection for the same matched text
    assert len(fore) == 1


def test_extract_from_pages_full_text_detection():
    """Clauses split across page boundaries are detected via full-text analysis."""
    extractor = ClauseExtractor()
    pages = [
        {"page_number": 1, "text": "The interest"},
        {"page_number": 2, "text": "rate shall be determined annually based on repo rate."},
    ]
    results = extractor.extract_from_pages(pages)
    types = [r["clause_type"] for r in results]
    assert "INTEREST_RATE" in types


def test_extract_from_pages_empty():
    """Empty page lists return empty results without error."""
    extractor = ClauseExtractor()
    assert extractor.extract_from_pages([]) == []


def test_extract_from_pages_all_empty_text():
    """Whitespace-only pages return empty results."""
    extractor = ClauseExtractor()
    pages = [{"page_number": 1, "text": "   "}, {"page_number": 2, "text": ""}]
    assert extractor.extract_from_pages(pages) == []


def test_extract_deduplication_prefers_page_anchored():
    """If a clause is found on a page, a full-text duplicate is not added."""
    extractor = ClauseExtractor()
    pages = [
        {"page_number": 1, "text": "The foreclosure process is described here."},
    ]
    results = extractor.extract_from_pages(pages)
    foreclosure_count = sum(1 for r in results if r["clause_type"] == "FORECLOSURE")
    assert foreclosure_count == 1
