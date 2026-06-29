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


def test_graph_endpoint(tmp_path):
    """The additive /documents/{id}/graph endpoint returns the persisted Knowledge
    Graph and 404s when absent — existing endpoints are unaffected."""
    db_file = tmp_path / "test_graph_api.db"
    db_session = setup_in_memory_db(f"sqlite:///{db_file}")

    from fastapi.testclient import TestClient
    import api.main as api_main
    from database import models

    db_session.init_db()
    client = TestClient(api_main.app)

    db = db_session.SessionLocal()
    inst = models.Institution(name="Graph Bank", category="bank", institution_type="bank",
                              domain="graphbank.example", homepage_url="https://graphbank.example")
    db.add(inst); db.commit(); db.refresh(inst)
    doc = models.Document(institution_id=inst.id, url="https://graphbank.example/k.pdf",
                          normalized_url="https://graphbank.example/k.pdf", status="downloaded", downloaded=True)
    db.add(doc); db.commit(); db.refresh(doc)
    ver = models.DocumentVersion(document_id=doc.id, sha256="sha-g", file_path="/tmp/k.pdf", is_current=True)
    db.add(ver); db.commit(); db.refresh(ver)
    db.add(models.KnowledgeGraph(
        document_version_id=ver.id, node_count=3, relationship_count=2, schema_version="1.0.0",
        graph={"nodes": [{"id": "document:x"}], "relationships": [], "statistics": {}, "metadata": {}},
    ))
    db.commit()
    doc_id = doc.id
    db.close()

    resp = client.get(f"/documents/{doc_id}/graph")
    assert resp.status_code == 200
    body = resp.json()
    assert body["node_count"] == 3
    assert body["relationship_count"] == 2
    assert body["graph"]["nodes"][0]["id"] == "document:x"

    assert client.get("/documents/999999/graph").status_code == 404


def test_risk_level_legacy_api_compatibility(tmp_path):
    """Public API exposes the legacy risk taxonomy while the richer Intelligence
    taxonomy is preserved internally (in `details`)."""
    db_file = tmp_path / "test_risk_compat.db"
    db_session = setup_in_memory_db(f"sqlite:///{db_file}")

    from fastapi.testclient import TestClient
    import api.main as api_main
    from database import models

    db_session.init_db()
    client = TestClient(api_main.app)

    db = db_session.SessionLocal()
    inst = models.Institution(name="RB", category="bank", institution_type="bank",
                              domain="rb.example", homepage_url="https://rb.example")
    db.add(inst); db.commit(); db.refresh(inst)
    doc = models.Document(institution_id=inst.id, url="https://rb.example/d",
                          normalized_url="https://rb.example/d", status="downloaded", downloaded=True)
    db.add(doc); db.commit(); db.refresh(doc)
    ver = models.DocumentVersion(document_id=doc.id, sha256="sha-r", file_path="/tmp/d", is_current=True)
    db.add(ver); db.commit(); db.refresh(ver)
    db.add(models.RiskAssessment(
        document_version_id=ver.id, risk_level="critical", score=100.0, rationale="x",
        details={"engine": "risk_intelligence", "risk_level": "critical", "overall_risk_score": 100.0,
                 "borrower_alerts": ["a"], "warnings": [], "risk_factors": ["HIGH_INTEREST"]},
    ))
    db.commit()
    doc_id = doc.id
    db.close()

    # /risks exposes the LEGACY level, but preserves the intelligence level in details.
    risks = client.get("/risks").json()
    assert risks and risks[0]["risk_level"] == "DANGEROUS"
    assert risks[0]["details"]["risk_level"] == "critical"

    # /alerts also exposes the legacy level.
    alerts = client.get(f"/documents/{doc_id}/alerts").json()
    assert alerts["risk_level"] == "DANGEROUS"
    assert alerts["borrower_alerts"] == ["a"]

    # Filter accepts the legacy value (matches the stored intelligence level)...
    assert len(client.get("/risks", params={"risk_level": "DANGEROUS"}).json()) == 1
    # ...and still accepts the internal value.
    assert len(client.get("/risks", params={"risk_level": "critical"}).json()) == 1
    # A non-matching legacy value returns nothing.
    assert client.get("/risks", params={"risk_level": "SAFE"}).json() == []


def test_crawl_api_key_auth(tmp_path, monkeypatch):
    """POST /crawl is protected by an optional API key; GET endpoints stay open."""
    db_file = tmp_path / "test_auth.db"
    db_session = setup_in_memory_db(f"sqlite:///{db_file}")

    from fastapi.testclient import TestClient
    import api.main as api_main
    from database import models  # noqa: F401 — ensure tables are registered

    db_session.init_db()
    client = TestClient(api_main.app)

    # Never actually spawn a crawler subprocess during the test.
    monkeypatch.setattr(api_main.subprocess, "Popen", lambda *a, **k: None)
    monkeypatch.setattr(api_main.subprocess, "run", lambda *a, **k: None)

    payload = {"start_url": "https://example.com", "max_pages": 1, "background": True}

    # 1. API_KEY not configured → development behavior preserved (no auth required).
    monkeypatch.delenv("API_KEY", raising=False)
    assert client.post("/crawl", json=payload).status_code == 200

    # 2. API_KEY configured → missing header is rejected.
    monkeypatch.setenv("API_KEY", "secret-key")
    assert client.post("/crawl", json=payload).status_code == 401

    # 3. Wrong key is rejected.
    assert client.post("/crawl", json=payload, headers={"X-API-Key": "wrong"}).status_code == 401

    # 4. Correct key is accepted.
    assert client.post("/crawl", json=payload, headers={"X-API-Key": "secret-key"}).status_code == 200

    # 5. Only /crawl is protected — GET endpoints remain open even with API_KEY set.
    assert client.get("/documents").status_code == 200


def test_health_liveness_readiness(tmp_path):
    """Liveness is dependency-free (always 200); readiness gates on the DB."""
    db_file = tmp_path / "test_health.db"
    db_session = setup_in_memory_db(f"sqlite:///{db_file}")

    from fastapi.testclient import TestClient
    import api.main as api_main

    db_session.init_db()
    client = TestClient(api_main.app)

    live = client.get("/health/live")
    assert live.status_code == 200 and live.json()["status"] == "alive"

    ready = client.get("/health/ready")
    assert ready.status_code == 200  # DB reachable → ready (qdrant best-effort)
    body = ready.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"] == "ok"

    # Existing /health still works (backward compatible).
    assert client.get("/health").json()["status"] == "ok"
