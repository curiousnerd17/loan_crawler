import pytest
from crawler.financial.engine import FinancialExtractor


def make_page(n, text):
    return {'page_number': n, 'text': text}


def test_detect_interest_and_apr_per_page():
    pages = [
        make_page(1, "Interest Rate: 12.5%\nProcessing Fee: Rs. 1,000"),
        make_page(2, "APR: 13.2%\nLate fee: Rs. 500"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    fields = {r['field_name']: r for r in res}
    assert 'interest_rate' in fields
    assert fields['interest_rate']['value'] == 12.5
    assert fields['interest_rate']['unit'] == '%'
    assert fields['interest_rate']['source_page'] == 1

    assert 'apr' in fields
    assert fields['apr']['value'] == 13.2
    assert fields['apr']['source_page'] == 2


def test_detect_money_and_units():
    pages = [make_page(1, "Processing Fee: ₹2,500\nBounce charge: 3000" )]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    # processing_fee should parse as number
    pf = [r for r in res if r['field_name']=='processing_fee']
    assert len(pf) == 1
    assert pf[0]['value'] == 2500.0


def test_cross_page_hyphenation_detection():
    # simulate 'pre-\npayment' split across pages
    pages = [
        make_page(1, "Some clause about pre-"),
        make_page(2, "payment charge: Rs. 1000")
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    pp = [r for r in res if r['field_name']=='prepayment_charge']
    assert len(pp) == 1
    assert pp[0]['value'] == 1000.0


def test_multi_currency_extraction():
    pages = [
        make_page(1, "Processing Fee: $1,200"),
        make_page(2, "Processing Fee: Rs 1,000"),
        make_page(3, "Processing Fee: €500"),
        make_page(4, "Processing Fee: £750"),
        make_page(5, "Processing Fee: INR 2,000"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    fees = [r for r in res if r['field_name']=='processing_fee']
    # Expect one detection per distinct numeric value
    vals_units = {(f['value'], f['unit']) for f in fees}
    assert (1200.0, 'USD') in vals_units
    assert (1000.0, 'INR') in vals_units
    assert (500.0, 'EUR') in vals_units
    assert (750.0, 'GBP') in vals_units
    assert (2000.0, 'INR') in vals_units


def test_percentage_variants():
    pages = [
        make_page(1, "Interest Rate: 12%"),
        make_page(2, "Interest Rate: 12 percent"),
        make_page(3, "Interest Rate: 12 per cent"),
        make_page(4, "Interest Rate: 12% p.a."),
        make_page(5, "Interest Rate: 12 per annum"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    ir = [r for r in res if r['field_name']=='interest_rate']
    # All variants represent same numeric value; engine dedupes by value, so ensure we have the normalized value
    assert any(r['value']==12.0 and r['unit']=='%' for r in ir)


def test_numeric_normalization_and_dedupe():
    pages = [
        make_page(1, "Processing Fee: Rs. 1,000"),
        make_page(2, "Processing Fee: Rs 1000"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    pf = [r for r in res if r['field_name']=='processing_fee']
    # Both formats should normalize to a single detection
    assert len(pf) == 1
    assert pf[0]['value'] == 1000.0


def test_page_mapping_split_phrase():
    # 'processing' on page1 and 'fee: Rs 1000' on page2 should match full-text and map to page2
    pages = [
        make_page(1, "processing"),
        make_page(2, "fee: Rs 1000"),
    ]
    fe = FinancialExtractor()
    res = fe.extract_from_pages(pages)
    pf = [r for r in res if r['field_name']=='processing_fee']
    assert len(pf) == 1
    assert pf[0]['value'] == 1000.0
    assert pf[0]['source_page'] == 2
