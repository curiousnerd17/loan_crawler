"""Production Validation harness for the integrated loan-intelligence pipeline.

Drives the REAL ``DocumentPipeline`` (OCR Intelligence → Clause → Financial → Risk →
Knowledge Graph → Database) over a corpus of documents, then scores the persisted
output against hand-authored ground truth (precision / recall / F1 for clause types,
financial field types, risk types and relationship types) and exercises the public
API. It modifies no product code — it only consumes the system through its real
entry points.

IMPORTANT — corpus provenance: genuine bank/NBFC PDFs are proprietary and are not
present in this repository. The fixtures below are *representative* documents that
reproduce the structure and wording of real Indian KFS / MITC / Loan Agreement /
Sanction Letter disclosures for the named institutions. Ground truth is authored by
hand from each fixture's text (independent of engine behavior). Treat the metrics as
a faithful measure of the pipeline on representative content, not as a substitute for
validation against the institutions' actual published documents.

Run:  PYTHONPATH=<repo> python validation/validate.py
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

SCRATCH = Path(os.environ.get("VALIDATION_DIR", Path(__file__).resolve().parent / "_run"))
SCRATCH.mkdir(parents=True, exist_ok=True)
DB_PATH = SCRATCH / "validation.db"
if DB_PATH.exists():
    DB_PATH.unlink()
os.environ["DATABASE_URL"] = "sqlite:///" + str(DB_PATH).replace("\\", "/")

import fitz  # PyMuPDF
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import session as db_session
db_session.engine = create_engine(os.environ["DATABASE_URL"], connect_args={"check_same_thread": False})
db_session.SessionLocal = sessionmaker(bind=db_session.engine, autoflush=False, autocommit=False)
db_session.init_db()

import crawler.pipelines as pipelines
from crawler.utils import normalize_url
from crawler.ocr import extract_document
from database import models


# --------------------------------------------------------------------------- #
# Section catalog — each section contributes text lines and its ground-truth
# clause / financial / risk types. Ground truth is the union over a document's
# sections. Numbers vary per institution but never change the *types*.
# --------------------------------------------------------------------------- #

def S(lines, clauses=(), financials=(), risks=()):
    return {"lines": lines, "clauses": set(clauses), "financials": set(financials), "risks": set(risks)}


def section(key, **vals):
    catalog = {
        "loan_amount": S([f"1. Loan Amount: The sanctioned loan amount is Rs. {vals.get('amt','5,00,000')}."],
                         financials={"LOAN_AMOUNT"}),
        "interest_high": S([f"2. Interest Rate: The rate of interest is {vals.get('r','24')}% per annum (fixed)."],
                           clauses={"INTEREST"}, financials={"INTEREST_RATE"}, risks={"HIGH_INTEREST"}),
        "interest_mod": S([f"2. Interest Rate: The rate of interest is {vals.get('r','11')}% per annum (fixed)."],
                          clauses={"INTEREST"}, financials={"INTEREST_RATE"}),
        "interest_floating": S([f"2. Interest Rate: The rate of interest is {vals.get('r','9.5')}% per annum (floating)."],
                               clauses={"INTEREST"}, financials={"INTEREST_RATE", "FLOATING_RATE"},
                               risks={"FLOATING_RATE"}),
        "penal": S([f"3. Penal Interest: Penal charges of {vals.get('p','3')}% per month apply on overdue amounts."],
                   clauses={"PENAL_INTEREST"}, financials={"PENAL_INTEREST"}, risks={"PENAL_INTEREST"}),
        "processing_fee": S([f"4. Processing Fee: A processing fee of Rs. {vals.get('f','10,000')} plus GST of 18% applies."],
                            clauses={"PROCESSING_FEE"}, financials={"PROCESSING_FEE", "GST"},
                            risks={"PROCESSING_FEE", "HIDDEN_CHARGES"}),
        "foreclosure": S([f"5. Foreclosure: Foreclosure charges of {vals.get('fc','4')}% of the outstanding principal apply."],
                         clauses={"FORECLOSURE"}, financials={"FORECLOSURE_CHARGES"}, risks={"FORECLOSURE_RISK"}),
        "prepayment": S([f"6. Prepayment: Part-prepayment is permitted subject to a {vals.get('pc','2')}% charge."],
                        clauses={"PREPAYMENT"}, financials={"PREPAYMENT_CHARGES"}, risks={"PREPAYMENT_RESTRICTIONS"}),
        "emi": S([f"7. Repayment: The loan is repayable in {vals.get('n','60')} monthly instalments (EMI) of Rs. {vals.get('emi','11,634')}."],
                 clauses={"EMI"}, financials={"EMI_AMOUNT"}),
        "recovery": S(["8. Recovery: On default the lender may initiate recovery proceedings and repossession of assets."],
                      clauses={"RECOVERY"}, risks={"RECOVERY_RISK"}),
        "arbitration": S([f"9. Arbitration: Disputes shall be subject to arbitration at {vals.get('city','Mumbai')}."],
                         clauses={"ARBITRATION"}, risks={"ARBITRATION"}),
        "insurance": S(["10. Insurance: Credit life insurance is bundled with the loan and financed by the lender."],
                       clauses={"INSURANCE"}, risks={"INSURANCE_BUNDLING"}),
        "collateral": S([f"11. Security: The loan is secured against {vals.get('sec','the mortgaged property')}."],
                        clauses={"COLLATERAL"}),
    }
    return catalog[key]


# --------------------------------------------------------------------------- #
# Corpus — representative documents across banks / NBFCs / HFCs and all 4 types.
# --------------------------------------------------------------------------- #

CORPUS = [
    ("SBI", "bank", "KFS", ["loan_amount", "interest_high", "penal", "processing_fee", "emi", "foreclosure"]),
    ("HDFC Bank", "bank", "KFS", ["loan_amount", "interest_high", "penal", "processing_fee", "foreclosure", "prepayment", "recovery"]),
    ("ICICI Bank", "bank", "MITC", ["interest_high", "penal", "processing_fee", "recovery", "arbitration", "insurance"]),
    ("Axis Bank", "bank", "MITC", ["interest_floating", "penal", "processing_fee", "emi", "arbitration"]),
    ("Kotak Mahindra Bank", "bank", "LOAN_AGREEMENT", ["interest_high", "penal", "recovery", "arbitration", "collateral", "foreclosure"]),
    ("Bank of Baroda", "bank", "SANCTION_LETTER", ["loan_amount", "interest_mod", "processing_fee", "emi"]),
    ("Canara Bank", "bank", "LOAN_AGREEMENT", ["interest_mod", "penal", "recovery", "collateral", "arbitration"]),
    ("Bajaj Finance", "nbfc", "KFS", ["loan_amount", "interest_high", "penal", "processing_fee", "foreclosure", "prepayment", "emi"]),
    ("Tata Capital", "nbfc", "MITC", ["interest_high", "penal", "processing_fee", "recovery", "insurance", "arbitration"]),
    ("Shriram Finance", "nbfc", "LOAN_AGREEMENT", ["interest_high", "penal", "recovery", "collateral", "arbitration", "foreclosure"]),
    ("Muthoot Finance", "nbfc", "KFS", ["loan_amount", "interest_high", "penal", "processing_fee", "collateral", "foreclosure"]),
    ("LIC Housing Finance", "hfc", "SANCTION_LETTER", ["loan_amount", "interest_floating", "processing_fee", "emi", "foreclosure"]),
]

DOC_TITLES = {
    "KFS": "KEY FACTS STATEMENT",
    "MITC": "MOST IMPORTANT TERMS AND CONDITIONS",
    "LOAN_AGREEMENT": "LOAN AGREEMENT",
    "SANCTION_LETTER": "SANCTION LETTER",
}


def build_documents():
    docs = []
    for idx, (inst, category, doc_type, section_keys) in enumerate(CORPUS):
        lines = [DOC_TITLES[doc_type], f"Lender: {inst}", f"Product: {'Gold Loan' if 'Muthoot' in inst else ('Home Loan' if doc_type=='SANCTION_LETTER' else 'Personal Loan')}"]
        gt_clauses, gt_fin, gt_risk = set(), set(), set()
        for key in section_keys:
            sec = section(key)
            lines.extend(sec["lines"])
            gt_clauses |= sec["clauses"]
            gt_fin |= sec["financials"]
            gt_risk |= sec["risks"]
        lines.append("This statement is issued in accordance with RBI Master Direction guidelines.")
        # Every representative fixture is intentionally PARTIAL (it omits some RBI-
        # mandated clauses), so a correct system flags a missing-mandatory-disclosure
        # risk. This is a true positive — author it into the ground truth.
        gt_risk.add("MISSING_MANDATORY_DISCLOSURE")
        path = SCRATCH / f"doc{idx:02d}_{inst.split()[0]}_{doc_type}.pdf"
        _write_pdf(path, lines)
        url = f"https://example.com/{inst.split()[0].lower()}/{doc_type.lower()}_{idx}.pdf"
        docs.append({
            "institution": inst, "category": category, "doc_type": doc_type, "path": path,
            "url": url, "gt_clauses": gt_clauses, "gt_financials": gt_fin, "gt_risks": gt_risk,
        })
    return docs


def _write_pdf(path, lines):
    doc = fitz.open()
    page = doc.new_page()
    y = 55
    for ln in lines:
        page.insert_text((55, y), ln, fontsize=11)
        y += 18
        if y > 770:
            page = doc.new_page(); y = 55
    doc.save(str(path)); doc.close()


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #

def prf(tp, fp, fn):
    p = tp / (tp + fp) if (tp + fp) else 1.0
    r = tp / (tp + fn) if (tp + fn) else 1.0
    f = 2 * p * r / (p + r) if (p + r) else 0.0
    return p, r, f


# --------------------------------------------------------------------------- #
# Drive the real pipeline
# --------------------------------------------------------------------------- #

def main():
    docs = build_documents()
    path_by_url = {normalize_url(d["url"]): d["path"] for d in docs}

    def fake_download(url, **kw):
        p = path_by_url[normalize_url(url)]
        return SimpleNamespace(path=p, file_size=p.stat().st_size, content_type="application/pdf", unchanged=False)

    pipelines.download_file = fake_download

    pipe = pipelines.DocumentPipeline()
    pipe.open_spider(None)

    bugs = []
    per_doc = []
    agg = {k: [0, 0, 0] for k in ("clauses", "financials", "risks", "relationships")}
    total_time = 0.0

    for d in docs:
        t0 = time.monotonic()
        try:
            pipe._process_pdf_item({"pdf": d["url"], "document_type": d["doc_type"]})
        except Exception as exc:  # a pipeline crash on a valid PDF is a Critical bug
            bugs.append(("CRITICAL", f"Pipeline raised on {d['institution']} {d['doc_type']}: {type(exc).__name__}: {exc}"))
            continue
        total_time += time.monotonic() - t0

        db = pipe.db
        doc_row = db.query(models.Document).filter(models.Document.url == normalize_url(d["url"])).first()
        version = None
        if doc_row is not None:
            version = (db.query(models.DocumentVersion)
                       .filter(models.DocumentVersion.document_id == doc_row.id)
                       .order_by(models.DocumentVersion.id.desc()).first())
        if version is None:
            bugs.append(("CRITICAL", f"No DocumentVersion persisted for {d['institution']} {d['doc_type']}"))
            continue

        # OCR quality (re-run the engine directly to read structured metrics)
        ocr = extract_document(str(d["path"]))

        # Persisted predictions (validates the full chain incl. DB mapping)
        pred_clauses = {c.clause_type for c in db.query(models.Clause).filter_by(document_version_id=version.id)} - {"UNKNOWN"}
        fin_rows = list(db.query(models.FinancialField).filter_by(document_version_id=version.id))
        pred_fin = {f.field_name for f in fin_rows if not (f.extras or {}).get("derived")}  # disclosed only
        risk_row = db.query(models.RiskAssessment).filter_by(document_version_id=version.id).first()
        pred_risks = set((risk_row.details or {}).get("risk_factors", [])) if risk_row else set()
        kg_row = db.query(models.KnowledgeGraph).filter_by(document_version_id=version.id).first()
        rel_types = set()
        kg_errors = 0
        if kg_row and kg_row.graph:
            rel_types = {r["type"] for r in kg_row.graph.get("relationships", [])}
            kg_errors = kg_row.graph.get("statistics", {}).get("error_count", 0)

        # Expected relationship types implied by the document's content. Every
        # fixture names an issuing institution + a product, references RBI guidelines
        # and (being partial) requires mandatory disclosures — so issued_by /
        # has_product / references / requires are all legitimately expected.
        gt_rel = {"issued_by", "has_product", "references", "requires"}
        if d["gt_clauses"]:
            gt_rel |= {"has_clause"}
        if d["gt_financials"]:
            gt_rel |= {"has_financial", "belongs_to"}
        if d["gt_risks"]:
            gt_rel |= {"has_risk", "derived_from"}

        scores = {}
        for name, gt, pred in (("clauses", d["gt_clauses"], pred_clauses),
                               ("financials", d["gt_financials"], pred_fin),
                               ("risks", d["gt_risks"], pred_risks),
                               ("relationships", gt_rel, rel_types)):
            tp = len(gt & pred); fp = len(pred - gt); fn = len(gt - pred)
            agg[name][0] += tp; agg[name][1] += fp; agg[name][2] += fn
            scores[name] = (prf(tp, fp, fn), sorted(gt - pred), sorted(pred - gt))

        if kg_errors:
            bugs.append(("HIGH", f"Knowledge Graph validation errors ({kg_errors}) for {d['institution']} {d['doc_type']}"))

        per_doc.append({
            "doc": f"{d['institution']} [{d['category']}] {d['doc_type']}",
            "ocr": f"{ocr.status}/{ocr.pdf_kind.value} conf={ocr.confidence:.2f} chars={len(ocr.body_text)}",
            "kg": f"{kg_row.node_count}n/{kg_row.relationship_count}e err={kg_errors}" if kg_row else "MISSING",
            "scores": scores,
        })

    _report(docs, per_doc, agg, bugs, total_time, pipe)


def _report(docs, per_doc, agg, bugs, total_time, pipe):
    line = "=" * 100
    print(line); print("PRODUCTION VALIDATION REPORT (representative corpus)"); print(line)
    print(f"Documents processed: {len(per_doc)}/{len(docs)} | avg pipeline time: "
          f"{(total_time/max(1,len(per_doc)))*1000:.0f} ms/doc\n")

    print(f"{'Document':<42} {'OCR':<34} {'KnowledgeGraph':<16}")
    print("-" * 100)
    for r in per_doc:
        print(f"{r['doc']:<42} {r['ocr']:<34} {r['kg']:<16}")

    print("\nPer-category micro-averaged metrics (vs hand-authored ground truth):")
    print(f"{'Category':<16} {'Precision':>10} {'Recall':>10} {'F1':>10}   (TP/FP/FN)")
    print("-" * 70)
    for name, (tp, fp, fn) in agg.items():
        p, r, f = prf(tp, fp, fn)
        print(f"{name:<16} {p:>10.3f} {r:>10.3f} {f:>10.3f}   ({tp}/{fp}/{fn})")

    print("\nPer-document misses (FN) / spurious (FP):")
    for r in per_doc:
        notes = []
        for cat, (_, miss, extra) in r["scores"].items():
            if miss: notes.append(f"{cat} FN={miss}")
            if extra: notes.append(f"{cat} FP={extra}")
        if notes:
            print(f"  {r['doc']}: " + " | ".join(notes))

    print("\nAPI validation (TestClient over the live DB):")
    try:
        from fastapi.testclient import TestClient
        import api.main as api_main
        client = TestClient(api_main.app)
        doc_id = pipe.db.query(models.Document).first().id
        for path in ("/documents", "/clauses", "/risks", "/financial_fields",
                     f"/documents/{doc_id}/alerts", f"/documents/{doc_id}/graph"):
            rc = client.get(path).status_code
            print(f"  {rc} GET {path}")
            if rc != 200:
                bugs.append(("HIGH", f"API endpoint {path} returned {rc}"))
    except Exception as exc:
        bugs.append(("HIGH", f"API validation failed: {exc}"))

    print("\nBUGS:")
    if not bugs:
        print("  none reproduced")
    else:
        for sev, msg in bugs:
            print(f"  [{sev}] {msg}")
    crit = sum(1 for s, _ in bugs if s == "CRITICAL")
    high = sum(1 for s, _ in bugs if s == "HIGH")
    print(f"\nCRITICAL={crit}  HIGH={high}")
    print(line)


if __name__ == "__main__":
    main()
