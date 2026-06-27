import os
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
from types import SimpleNamespace
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import crawler.pipelines as pipelines
from database import session as db_session
from database import models


def setup_in_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    db_session.engine = engine
    db_session.SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db_session.init_db()


def test_pipeline_persists_financials_and_risk(tmp_path, monkeypatch):
    setup_in_memory_db()

    # prepare fake download file path
    fake_file = tmp_path / "doc.pdf"
    fake_file.write_text("PDF_BINARY_PLACEHOLDER")

    # monkeypatch functions inside pipelines module
    monkeypatch.setattr(pipelines, "download_file", lambda url: SimpleNamespace(path=fake_file, file_size=1234, content_type="application/pdf", unchanged=False))

    # create a fake extraction with pages containing both clause and financial strings
    ExtractionResult = pipelines.extract_pdf.__annotations__.get('return') if hasattr(pipelines.extract_pdf, '__annotations__') else None

    fake_pages = [
        {"page_number": 1, "text": "Interest Rate: 12%\nProcessing Fee: Rs. 1,000"},
        {"page_number": 2, "text": "Prepayment charge: Rs. 5000\nRecovery clause applies."},
    ]

    class FakeExtraction:
        def __init__(self):
            self.raw_text = "\n".join(p['text'] for p in fake_pages)
            self.page_count = len(fake_pages)
            self.pages = fake_pages
            self.extraction_method = "fake"

    monkeypatch.setattr(pipelines, "extract_pdf", lambda path: FakeExtraction())
    monkeypatch.setattr(pipelines, "ocr_pdf", lambda path: None)
    monkeypatch.setattr(pipelines, "file_sha256", lambda path: "sha-test-123")
    monkeypatch.setattr(pipelines, "text_fingerprint", lambda text: "fp-test-123")

    # stub document detection and classifiers
    monkeypatch.setattr(pipelines, "detect_document_with_confidence", lambda text, url=None: SimpleNamespace(document_type="loan_agreement", confidence=0.9, as_dict=lambda: {"document_type": "loan_agreement"}))
    monkeypatch.setattr(pipelines, "classify_document", lambda text: {})
    monkeypatch.setattr(pipelines, "classify_primary_product", lambda text: None)

    # run pipeline
    pipeline = pipelines.DocumentPipeline()
    pipeline.open_spider(None)

    item = {"pdf": "http://example.com/doc.pdf", "document_type": "loan_agreement"}
    pipeline._process_pdf_item(item)

    # assert persisted rows
    db = pipeline.db
    doc = db.query(models.Document).first()
    assert doc is not None
    version = db.query(models.DocumentVersion).filter_by(document_id=doc.id).first()
    assert version is not None

    fin_rows = db.query(models.FinancialField).filter_by(document_version_id=version.id).all()
    assert any(f.field_name == 'processing_fee' for f in fin_rows)
    assert any(f.field_name == 'prepayment_charge' or 'prepayment' in (f.field_name or '') for f in fin_rows)

    clauses = db.query(models.Clause).filter_by(document_version_id=version.id).all()
    assert len(clauses) >= 1

    risks = db.query(models.RiskAssessment).filter_by(document_version_id=version.id).all()
    assert len(risks) == 1
    r = risks[0]
    assert r.details is not None
    assert 'risk_factors' in r.details
    assert 'warnings' in r.details
    assert 'borrower_alerts' in r.details
