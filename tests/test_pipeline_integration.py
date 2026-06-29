import os
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
from types import SimpleNamespace
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import crawler.pipelines as pipelines
from crawler.ocr import BoundingBox, OcrDocument, OcrPage, PageKind, PdfKind, TextBlock
from database import session as db_session
from database import models


def setup_in_memory_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    db_session.engine = engine
    db_session.SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db_session.init_db()


# A representative KFS — exercises clause, financial, risk and graph extraction.
KFS_LINES = [
    "KEY FACTS STATEMENT",
    "1. Interest Rate: The rate of interest is 24% per annum.",
    "2. Penal Interest: Penal charges of 3% per month apply on overdue amounts.",
    "3. Processing Fee: A processing fee of Rs. 10,000 applies.",
    "4. Foreclosure: Foreclosure charges of 4% of the outstanding principal apply.",
    "5. Recovery: On default the lender may initiate recovery proceedings.",
]


def _ocr_document_from_lines(lines):
    """Build a structured OcrDocument (one TextBlock per line) — what the OCR
    Intelligence engine would return for a digital PDF."""
    blocks = [
        TextBlock(
            text=line, confidence=1.0,
            bbox=BoundingBox(0.0, i * 12.0, 400.0, i * 12.0 + 10.0),
            page_number=1, reading_order=i,
        )
        for i, line in enumerate(lines)
    ]
    page = OcrPage(page_number=1, kind=PageKind.DIGITAL, width=600.0, height=800.0, text_blocks=blocks)
    return OcrDocument(status="ok", pdf_kind=PdfKind.DIGITAL, page_count=1, pages=[page])


def test_pipeline_persists_intelligence_outputs(tmp_path, monkeypatch):
    """The pipeline runs the Intelligence chain (OCR → Clause → Financial → Risk →
    Knowledge Graph) and persists every stage (Phase 10 integration)."""
    setup_in_memory_db()

    fake_file = tmp_path / "doc.pdf"
    fake_file.write_text("PDF_BINARY_PLACEHOLDER")

    monkeypatch.setattr(
        pipelines, "download_file",
        lambda url, **kwargs: SimpleNamespace(path=fake_file, file_size=1234, content_type="application/pdf", unchanged=False),
    )

    raw = "\n".join(KFS_LINES)

    class FakeExtraction:
        def __init__(self):
            self.raw_text = raw
            self.page_count = 1
            self.pages = [{"page_number": 1, "text": raw}]
            self.extraction_method = "fake"

    monkeypatch.setattr(pipelines, "extract_pdf", lambda path: FakeExtraction())
    # OCR Intelligence now feeds the chain — return the structured OcrDocument.
    monkeypatch.setattr(pipelines, "extract_document", lambda path: _ocr_document_from_lines(KFS_LINES))
    monkeypatch.setattr(pipelines, "file_sha256", lambda path: "sha-test-123")
    monkeypatch.setattr(pipelines, "text_fingerprint", lambda text: "fp-test-123")

    pipeline = pipelines.DocumentPipeline()
    pipeline.open_spider(None)
    pipeline._process_pdf_item({"pdf": "http://example.com/doc.pdf", "document_type": "KFS"})

    db = pipeline.db
    doc = db.query(models.Document).first()
    assert doc is not None
    version = db.query(models.DocumentVersion).filter_by(document_id=doc.id).first()
    assert version is not None

    # Clause Intelligence — canonical taxonomy + rich extras.
    clauses = db.query(models.Clause).filter_by(document_version_id=version.id).all()
    assert len(clauses) >= 3
    clause_types = {c.clause_type for c in clauses}
    assert {"INTEREST", "PENAL_INTEREST"} & clause_types
    assert all((c.extras or {}).get("engine") == "clause_intelligence" for c in clauses)

    # Financial Intelligence.
    fins = db.query(models.FinancialField).filter_by(document_version_id=version.id).all()
    field_names = {f.field_name for f in fins}
    assert "INTEREST_RATE" in field_names
    assert all((f.extras or {}).get("engine") == "financial_intelligence" for f in fins)

    # Risk Intelligence — backward-compatible details keys preserved for /alerts.
    risks = db.query(models.RiskAssessment).filter_by(document_version_id=version.id).all()
    assert len(risks) == 1
    r = risks[0]
    assert r.details is not None
    for key in ("risk_factors", "warnings", "borrower_alerts", "risk_level", "overall_risk_score"):
        assert key in r.details
    assert r.risk_level in {"safe", "low", "medium", "high", "critical"}
    assert r.details.get("engine") == "risk_intelligence"

    # Knowledge Graph — persisted in the additive table.
    graphs = db.query(models.KnowledgeGraph).filter_by(document_version_id=version.id).all()
    assert len(graphs) == 1
    assert graphs[0].node_count >= 1
    assert "nodes" in (graphs[0].graph or {})

    db.remove()


def test_pipeline_degrades_on_unreadable_pdf(tmp_path, monkeypatch):
    """A document OCR Intelligence cannot read must still complete (degraded), never
    crash, and still persist a (possibly empty) risk row + knowledge graph."""
    setup_in_memory_db()

    fake_file = tmp_path / "bad.pdf"
    fake_file.write_text("not a real pdf")

    monkeypatch.setattr(
        pipelines, "download_file",
        lambda url, **kwargs: SimpleNamespace(path=fake_file, file_size=10, content_type="application/pdf", unchanged=False),
    )

    class FakeExtraction:
        raw_text = ""
        page_count = 0
        pages: list = []
        extraction_method = "fake"

    monkeypatch.setattr(pipelines, "extract_pdf", lambda path: FakeExtraction())
    # OCR Intelligence returns a corrupted document — the chain must degrade.
    monkeypatch.setattr(
        pipelines, "extract_document",
        lambda path: OcrDocument(status="corrupted", pdf_kind=PdfKind.CORRUPTED, page_count=0),
    )
    monkeypatch.setattr(pipelines, "file_sha256", lambda path: "sha-bad")
    monkeypatch.setattr(pipelines, "text_fingerprint", lambda text: None)

    pipeline = pipelines.DocumentPipeline()
    pipeline.open_spider(None)
    pipeline._process_pdf_item({"pdf": "http://example.com/bad.pdf", "document_type": "KFS"})

    db = pipeline.db
    version = db.query(models.DocumentVersion).first()
    assert version is not None
    # Risk row still written (degraded), graph still built (at least a Document node).
    assert db.query(models.RiskAssessment).filter_by(document_version_id=version.id).count() == 1
    assert db.query(models.KnowledgeGraph).filter_by(document_version_id=version.id).count() == 1
    db.remove()
