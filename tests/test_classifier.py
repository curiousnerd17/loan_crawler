from crawler.classifier import classify_document, classify_primary_product


def test_product_classifier_scores_home_loan():
    text = "This home loan agreement includes housing loan interest and foreclosure charges."
    results = classify_document(text)
    assert results[0]["product"] == "Home Loan"
    assert results[0]["confidence"] > 0


def test_green_loan_supported():
    primary = classify_primary_product("Green loan for solar loan and energy efficient assets.")
    assert primary["product"] == "Green Loan"
