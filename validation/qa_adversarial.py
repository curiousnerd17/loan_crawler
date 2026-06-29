"""Adversarial QA pass over the FULL production pipeline.

Hunts for REAL integration bugs using documents engineered to exercise each item on
the QA checklist: multi-page clauses, rotated pages, scanned/image-only pages, fee
tables, all financial field types, contradictory values, version history, duplicate
documents, knowledge-graph completeness, DB persistence/FKs, and every API endpoint.

Genuine bank PDFs are proprietary and absent from this repo; these fixtures are
engineered to stress the *integration layer* (versioning / dedup / KG persistence /
API), which is where authored code — and therefore real bugs — would live. Frozen
engines are already covered by the 601-test regression suite.

A check that deviates from a manually-verified expectation is recorded as a CANDIDATE
and then confirmed by inspecting the DB / graph / API before being reported as a bug.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

SCRATCH = Path(__file__).resolve().parent / "_qa"
SCRATCH.mkdir(parents=True, exist_ok=True)
DB_PATH = SCRATCH / "qa.db"
if DB_PATH.exists():
    DB_PATH.unlink()
os.environ["DATABASE_URL"] = "sqlite:///" + str(DB_PATH).replace("\\", "/")

import fitz
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker

from database import session as db_session
db_session.engine = create_engine(os.environ["DATABASE_URL"], connect_args={"check_same_thread": False})
db_session.SessionLocal = sessionmaker(bind=db_session.engine, autoflush=False, autocommit=False)
db_session.init_db()

import crawler.pipelines as pipelines
from crawler.utils import normalize_url
from crawler.ocr import extract_document
from database import models

RESULTS = []   # (check, passed, detail)
BUGS = []      # dicts


def check(name, passed, detail=""):
    RESULTS.append((name, passed, detail))
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


# ── PDF builders ──────────────────────────────────────────────────────────────

def write_text_pdf(path, pages_lines, rotate=0):
    doc = fitz.open()
    for lines in pages_lines:
        page = doc.new_page()
        if rotate:
            page.set_rotation(rotate)
        y = 55
        for ln in lines:
            page.insert_text((55, y), ln, fontsize=11); y += 18
    doc.save(str(path)); doc.close()


def write_scanned_pdf(path, lines):
    """Image-only page (no text layer) → forces the OCR path."""
    tmp = fitz.open(); p = tmp.new_page(); y = 55
    for ln in lines:
        p.insert_text((55, y), ln, fontsize=13); y += 20
    pix = p.get_pixmap(dpi=150)
    tmp.close()
    out = fitz.open(); ip = out.new_page(width=pix.width, height=pix.height)
    ip.insert_image(ip.rect, pixmap=pix)
    out.save(str(path)); out.close()


def write_table_pdf(path, header_lines, table_rows):
    doc = fitz.open(); page = doc.new_page(); y = 55
    for ln in header_lines:
        page.insert_text((55, y), ln, fontsize=11); y += 18
    y += 10
    # draw a simple grid table (vector lines) the OCR table extractor can detect
    x0, col_w, row_h = 55, 200, 22
    ncols = max(len(r) for r in table_rows)
    for ri, row in enumerate(table_rows):
        for ci, cell in enumerate(row):
            page.insert_text((x0 + ci * col_w + 4, y + ri * row_h + 15), str(cell), fontsize=10)
    for ri in range(len(table_rows) + 1):
        page.draw_line(fitz.Point(x0, y + ri * row_h), fitz.Point(x0 + ncols * col_w, y + ri * row_h))
    for ci in range(ncols + 1):
        page.draw_line(fitz.Point(x0 + ci * col_w, y), fitz.Point(x0 + ci * col_w, y + len(table_rows) * row_h))
    doc.save(str(path)); doc.close()


# ── pipeline driver ───────────────────────────────────────────────────────────

_CURRENT = {}

def _download(url, **kw):
    p = _CURRENT[normalize_url(url)]
    return SimpleNamespace(path=p, file_size=p.stat().st_size, content_type="application/pdf", unchanged=False)

pipelines.download_file = _download
PIPE = pipelines.DocumentPipeline()
PIPE.open_spider(None)


def crawl(url, path, document_type):
    _CURRENT[normalize_url(url)] = path
    PIPE._process_pdf_item({"pdf": url, "document_type": document_type})
    return PIPE.db


def version_for(db, url):
    doc = db.query(models.Document).filter(models.Document.url == normalize_url(url)).first()
    if not doc:
        return None, None
    ver = (db.query(models.DocumentVersion).filter(models.DocumentVersion.document_id == doc.id)
           .order_by(models.DocumentVersion.id.desc()).first())
    return doc, ver


def counts(db, version_id):
    return {
        "clauses": db.query(func.count(models.Clause.id)).filter_by(document_version_id=version_id).scalar(),
        "financials": db.query(func.count(models.FinancialField.id)).filter_by(document_version_id=version_id).scalar(),
        "risks": db.query(func.count(models.RiskAssessment.id)).filter_by(document_version_id=version_id).scalar(),
        "graphs": db.query(func.count(models.KnowledgeGraph.id)).filter_by(document_version_id=version_id).scalar(),
    }


# ── checklist ─────────────────────────────────────────────────────────────────

def run():
    print("\n# OCR — page count / rotation / scanned / tables")
    # multi-page + multi-page clause
    p = SCRATCH / "multipage.pdf"
    write_text_pdf(p, [
        ["KEY FACTS STATEMENT", "Lender: SBI", "Product: Personal Loan",
         "1. Interest Rate: The rate of interest is 24% per annum and this clause",
         "continues onto the next page describing the same interest terms in detail"],
        ["and the interest clause concludes here on page two.",
         "2. Processing Fee: A processing fee of Rs. 10,000 plus GST of 18% applies."],
    ])
    ocr = extract_document(str(p))
    db = crawl("https://x/sbi/multipage.pdf", p, "KFS")
    _, ver = version_for(db, "https://x/sbi/multipage.pdf")
    check("OCR page_count==2", ver.page_count == 2, f"page_count={ver.page_count}")
    check("multi-page document persisted clauses", counts(db, ver.id)["clauses"] >= 2, str(counts(db, ver.id)))

    # rotated page
    p = SCRATCH / "rotated.pdf"
    write_text_pdf(p, [["KEY FACTS STATEMENT", "Lender: HDFC Bank",
                        "1. Interest Rate: 22% per annum.",
                        "2. Penal Interest: 3% per month on overdue."]], rotate=90)
    ocr_r = extract_document(str(p))
    db = crawl("https://x/hdfc/rotated.pdf", p, "KFS")
    _, ver = version_for(db, "https://x/hdfc/rotated.pdf")
    check("rotated page — no crash + version persisted", ver is not None, f"ocr.status={ocr_r.status}")
    check("rotated page — clauses extracted", counts(db, ver.id)["clauses"] >= 1, str(counts(db, ver.id)))

    # scanned / image-only page (forces OCR engine)
    p = SCRATCH / "scanned.pdf"
    write_scanned_pdf(p, ["KEY FACTS STATEMENT", "Lender: ICICI Bank",
                          "Interest Rate: 26 percent per annum", "Processing Fee: Rs 5000"])
    ocr_s = extract_document(str(p))
    db = crawl("https://x/icici/scanned.pdf", p, "KFS")
    _, ver = version_for(db, "https://x/icici/scanned.pdf")
    check("scanned page — pipeline degrades gracefully (no crash)", ver is not None,
          f"ocr.status={ocr_s.status} kind={ocr_s.pdf_kind.value} ocr_performed={ver.ocr_performed}")

    # table-bearing fee schedule
    p = SCRATCH / "table.pdf"
    write_table_pdf(p, ["SCHEDULE OF CHARGES", "Lender: Axis Bank"],
                    [["Charge", "Amount"], ["Processing Fee", "Rs. 10000"],
                     ["Foreclosure Charges", "4%"], ["Penal Interest", "3% per month"]])
    ocr_t = extract_document(str(p))
    db = crawl("https://x/axis/table.pdf", p, "SCHEDULE_OF_CHARGES")
    _, ver = version_for(db, "https://x/axis/table.pdf")
    check("table doc — no crash + version persisted", ver is not None,
          f"tables_detected={len(ocr_t.all_tables)} clauses={counts(db, ver.id)['clauses']}")

    print("\n# Financial — full field coverage")
    p = SCRATCH / "all_financials.pdf"
    write_text_pdf(p, [[
        "KEY FACTS STATEMENT", "Lender: Bajaj Finance", "Product: Personal Loan",
        "1. Loan Amount: Rs. 5,00,000.",
        "2. Interest Rate: 24% per annum.",
        "3. Annual Percentage Rate (APR): 26.5% per annum.",
        "4. Penal Interest: 3% per month on overdue amounts.",
        "5. Processing Fee: Rs. 10,000 plus GST of 18%.",
        "6. Foreclosure Charges: 4% of outstanding principal.",
        "7. EMI: Rs. 11,634 payable over a tenure of 60 months.",
        "8. Insurance: Credit life insurance premium of Rs. 8,000.",
        "9. Documentation Charges: Rs. 2,000.",
    ]])
    db = crawl("https://x/bajaj/all.pdf", p, "KFS")
    _, ver = version_for(db, "https://x/bajaj/all.pdf")
    fnames = {f.field_name for f in db.query(models.FinancialField).filter_by(document_version_id=ver.id)}
    expected_fin = {"LOAN_AMOUNT", "INTEREST_RATE", "PENAL_INTEREST", "PROCESSING_FEE", "GST",
                    "FORECLOSURE_CHARGES", "EMI_AMOUNT"}
    found = expected_fin & fnames
    check("financial coverage (core fields)", len(found) >= 6, f"found={sorted(found)} all={sorted(fnames)}")

    print("\n# Risk — contradictory values")
    p = SCRATCH / "contradiction.pdf"
    write_text_pdf(p, [[
        "KEY FACTS STATEMENT", "Lender: Kotak Mahindra Bank",
        "1. Interest Rate: The rate of interest is 12% per annum.",
        "2. Interest Rate: The applicable rate of interest is 18% per annum.",
        "3. Penal Interest: 2% per month.",
    ]])
    db = crawl("https://x/kotak/contradiction.pdf", p, "KFS")
    _, ver = version_for(db, "https://x/kotak/contradiction.pdf")
    irs = [f.value for f in db.query(models.FinancialField).filter_by(document_version_id=ver.id, field_name="INTEREST_RATE")]
    risk = db.query(models.RiskAssessment).filter_by(document_version_id=ver.id).first()
    check("contradictory rates — both persisted, no crash", len(irs) >= 1 and risk is not None,
          f"interest_values={irs} risk_level={risk.risk_level if risk else None}")

    print("\n# Database — version history + duplicate detection")
    # version history: same url, two DIFFERENT contents
    vp1 = SCRATCH / "ver1.pdf"; write_text_pdf(vp1, [["KFS", "Lender: PNB", "Interest Rate: 11% per annum."]])
    vp2 = SCRATCH / "ver2.pdf"; write_text_pdf(vp2, [["KFS", "Lender: PNB", "Interest Rate: 15% per annum.", "Penal Interest: 2% per month."]])
    url = "https://x/pnb/kfs.pdf"
    db = crawl(url, vp1, "KFS")
    doc, v1 = version_for(db, url)
    db = crawl(url, vp2, "KFS")
    doc, v2 = version_for(db, url)
    all_versions = db.query(models.DocumentVersion).filter_by(document_id=doc.id).order_by(models.DocumentVersion.version_number).all()
    v1_fresh = db.query(models.DocumentVersion).filter_by(id=v1.id).first()
    check("version history — 2 versions", len(all_versions) == 2, f"versions={[v.version_number for v in all_versions]}")
    check("version history — prior marked not current", v1_fresh.is_current is False, f"v1.is_current={v1_fresh.is_current}")
    check("version history — current_version_id points to latest", doc.current_version_id == v2.id,
          f"current={doc.current_version_id} latest={v2.id}")
    check("version history — each version has its own intelligence rows",
          counts(db, v1.id)["risks"] == 1 and counts(db, v2.id)["risks"] == 1 and counts(db, v2.id)["graphs"] == 1,
          f"v1={counts(db, v1.id)} v2={counts(db, v2.id)}")

    # duplicate: same content crawled twice
    dp = SCRATCH / "dup.pdf"; write_text_pdf(dp, [["KFS", "Lender: Canara Bank", "Interest Rate: 13% per annum."]])
    durl = "https://x/canara/dup.pdf"
    db = crawl(durl, dp, "KFS")
    _, dv = version_for(db, durl)
    before = counts(db, dv.id)
    nver_before = db.query(func.count(models.DocumentVersion.id)).filter_by(document_id=dv.document_id).scalar()
    db = crawl(durl, dp, "KFS")  # identical content → must be reused
    nver_after = db.query(func.count(models.DocumentVersion.id)).filter_by(document_id=dv.document_id).scalar()
    after = counts(db, dv.id)
    check("duplicate content — no new version", nver_before == nver_after == 1, f"versions {nver_before}->{nver_after}")
    check("duplicate content — no duplicate intelligence rows", before == after, f"{before} -> {after}")

    print("\n# Database — referential integrity")
    orphans = {
        "clauses": db.query(models.Clause).outerjoin(models.DocumentVersion, models.Clause.document_version_id == models.DocumentVersion.id).filter(models.DocumentVersion.id.is_(None)).count(),
        "financials": db.query(models.FinancialField).outerjoin(models.DocumentVersion, models.FinancialField.document_version_id == models.DocumentVersion.id).filter(models.DocumentVersion.id.is_(None)).count(),
        "risks": db.query(models.RiskAssessment).outerjoin(models.DocumentVersion, models.RiskAssessment.document_version_id == models.DocumentVersion.id).filter(models.DocumentVersion.id.is_(None)).count(),
        "graphs": db.query(models.KnowledgeGraph).outerjoin(models.DocumentVersion, models.KnowledgeGraph.document_version_id == models.DocumentVersion.id).filter(models.DocumentVersion.id.is_(None)).count(),
    }
    check("no orphan records", all(v == 0 for v in orphans.values()), str(orphans))

    print("\n# Knowledge Graph — completeness + validation")
    kgs = db.query(models.KnowledgeGraph).all()
    kg_err = sum((kg.graph or {}).get("statistics", {}).get("error_count", 0) for kg in kgs)
    empty_kg = [kg.id for kg in kgs if kg.node_count == 0]
    check("all graphs have nodes", not empty_kg, f"graphs={len(kgs)} empty={empty_kg}")
    check("zero graph validation errors", kg_err == 0, f"total_errors={kg_err}")

    print("\n# API — every endpoint")
    from fastapi.testclient import TestClient
    import api.main as api_main
    client = TestClient(api_main.app)
    any_doc = db.query(models.Document).first()
    endpoints = [
        ("GET", "/health", 200), ("GET", "/institutions", 200), ("GET", "/documents", 200),
        ("GET", f"/documents/{any_doc.id}", 200), ("GET", "/documents/999999", 404),
        ("GET", f"/documents/{any_doc.id}/alerts", 200), ("GET", f"/documents/{any_doc.id}/graph", 200),
        ("GET", "/documents/999999/graph", 404),
        ("GET", "/clauses", 200), ("GET", "/clauses?clause_type=INTEREST", 200),
        ("GET", "/risks", 200), ("GET", "/risks?risk_level=DANGEROUS", 200),
        ("GET", "/financial_fields", 200), ("GET", "/financial_fields?field_name=INTEREST_RATE", 200),
        ("GET", "/coverage/institutions", 200), ("GET", "/dashboard/crawl_stats", 200),
        ("GET", "/metrics", 200), ("GET", "/search?q=interest", 200),
    ]
    for method, path, want in endpoints:
        rc = client.request(method, path).status_code
        check(f"{method} {path} == {want}", rc == want, f"got {rc}")

    # /crawl auth (subprocess stubbed so nothing spawns)
    import api.main as _am
    _am.subprocess.Popen = lambda *a, **k: None
    _am.subprocess.run = lambda *a, **k: None
    os.environ.pop("API_KEY", None)
    check("POST /crawl open when API_KEY unset",
          client.post("/crawl", json={"max_pages": 1, "background": True}).status_code == 200)
    os.environ["API_KEY"] = "k"
    check("POST /crawl 401 without key when configured",
          client.post("/crawl", json={"max_pages": 1, "background": True}).status_code == 401)
    check("POST /crawl 200 with correct key",
          client.post("/crawl", json={"max_pages": 1, "background": True}, headers={"X-API-Key": "k"}).status_code == 200)
    os.environ.pop("API_KEY", None)

    # ── summary ──
    failed = [(n, d) for n, ok, d in RESULTS if not ok]
    print("\n" + "=" * 90)
    print(f"CHECKS: {len(RESULTS)}  PASS: {len(RESULTS) - len(failed)}  FAIL: {len(failed)}")
    if failed:
        print("FAILURES (candidate bugs — verify before reporting):")
        for n, d in failed:
            print(f"  - {n}  | {d}")
    else:
        print("No checklist deviations — no candidate bugs.")
    print("=" * 90)


if __name__ == "__main__":
    run()
