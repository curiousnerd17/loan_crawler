from crawler.document_detector import detect_document, detect_document_with_confidence


def test_detect_kfs():
    text = "This is a Key Fact Statement for personal loans"
    assert detect_document(text) == "KFS"


def test_detect_mitc_from_url_and_anchor():
    result = detect_document_with_confidence(
        "Most Important Terms and Conditions",
        url="https://example.com/docs/mitc-personal-loan.pdf",
    )
    assert result.document_type == "MITC"
    assert result.confidence >= 0.75


def test_detect_none():
    text = "Welcome to our bank homepage"
    assert detect_document(text) is None


def test_detect_recovery_policy():
    assert detect_document("Debt Recovery Policy and collection process") == "RECOVERY_POLICY"
