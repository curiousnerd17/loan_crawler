import os
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def setup_in_memory_db(db_url: str = "sqlite:///:memory:"):
    from database import session as db_session

    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    db_session.engine = engine
    db_session.SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    # defer creating tables until models are imported (caller should call init_db())
    return db_session


def test_api_endpoints_basic(monkeypatch, tmp_path):
    db_file = tmp_path / "test_api_monitoring.db"
    db_url = f"sqlite:///{db_file}" 
    db_session = setup_in_memory_db(db_url)

    # import FastAPI app after DB is configured
    from fastapi.testclient import TestClient
    import api.main as api_main
    from database import models

    # now that models are imported, create tables
    db_session.init_db()

    client = TestClient(api_main.app)

    # seed a simple institution and a document/version with financial and risk
    db = db_session.SessionLocal()
    inst = models.Institution(
        name="Test Bank",
        category="bank",
        institution_type="bank",
        domain="testbank.example",
        homepage_url="https://testbank.example",
    )
    db.add(inst)
    db.commit()
    db.refresh(inst)

    doc = models.Document(
        institution_id=inst.id,
        url="https://testbank.example/doc1",
        normalized_url="https://testbank.example/doc1",
        status="downloaded",
        downloaded=True,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    version = models.DocumentVersion(
        document_id=doc.id,
        sha256="sha-test",
        file_path="/tmp/doc.pdf",
        file_size=123,
        page_count=1,
        mime_type="application/pdf",
        is_current=True,
        extracted=True,
        ocr_performed=False,
    )
    db.add(version)
    db.commit()
    db.refresh(version)

    fin = models.FinancialField(
        document_version_id=version.id,
        field_name="processing_fee",
        value=2500.0,
        unit="INR",
        confidence=0.9,
        matched_text="Processing fee: 2500",
        page_number=1,
    )
    db.add(fin)

    risk = models.RiskAssessment(
        document_version_id=version.id,
        risk_level="CAUTION",
        score=0.6,
        rationale="test",
        details={"borrower_alerts": ["alert"], "warnings": ["warn"], "risk_level": "CAUTION", "overall_risk_score": 0.6},
    )
    db.add(risk)
    db.commit()

    # financial_fields endpoint
    resp = client.get("/financial_fields", params={"document_id": doc.id})
    assert resp.status_code == 200
    j = resp.json()
    assert any(f["field_name"] == "processing_fee" for f in j)

    # document alerts endpoint
    resp = client.get(f"/documents/{doc.id}/alerts")
    assert resp.status_code == 200
    assert resp.json().get("borrower_alerts") == ["alert"]

    # coverage endpoint
    resp = client.get("/coverage/institutions")
    assert resp.status_code == 200
    cov = resp.json()
    assert any(c.get("institution_id") == inst.id for c in cov)

    # crawl stats and metrics
    resp = client.get("/dashboard/crawl_stats")
    assert resp.status_code == 200

    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "# HELP" in resp.text or resp.headers.get("content-type")
