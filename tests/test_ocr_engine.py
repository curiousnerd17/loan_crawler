"""Comprehensive tests for the OCR Intelligence Engine (requirement 16).

Synthetic PDFs are built on the fly with PyMuPDF and synthetic images with OpenCV,
so the suite is deterministic and needs neither the Tesseract binary nor any
network. The scanned/OCR path is exercised through an injected mock OCR backend —
which is exactly the pluggability the abstract interface promises.
"""

from __future__ import annotations

import json

import fitz
import numpy as np
import pytest

try:
    import cv2
except Exception:  # pragma: no cover
    cv2 = None

from crawler.ocr import (
    BlockRole,
    BoundingBox,
    CorruptedPdfError,
    EasyOcrEngine,
    ImageRegion,
    NullOcrEngine,
    OcrDocument,
    OcrEngine,
    OcrEngineUnavailable,
    OcrIntelligenceEngine,
    OcrWord,
    PageContext,
    PageKind,
    PaddleOcrEngine,
    PdfKind,
    Signature,
    StampKind,
    TesseractEngine,
    get_default_engine,
    get_engine,
    ocr_pdf,
    register_engine,
)
from crawler.ocr import (
    CompositeTableExtractor,
    OpenCvLineTableExtractor,
    Stamp,
    VectorGridTableExtractor,
)
from crawler.ocr.interfaces import LayoutAnalyzer, SignatureDetector, StampDetector
from crawler.ocr.regions import HeuristicSignatureDetector, OpenCvStampDetector
from crawler.ocr import pdf_analyzer as _pdf_analyzer_mod


# --------------------------------------------------------------------------- #
# Helpers / fixtures
# --------------------------------------------------------------------------- #


class MockOcrEngine(OcrEngine):
    """Deterministic OCR backend used to exercise the scanned path."""

    name = "mock"

    def __init__(self, words: list[OcrWord] | None = None):
        self._words = words or [
            OcrWord("SCANNED", 0.92, BoundingBox(40, 40, 160, 60), "mock"),
            OcrWord("CONTENT", 0.88, BoundingBox(40, 80, 160, 100), "mock"),
        ]

    def recognize(self, image, *, languages=("en",)):
        return list(self._words)


class ExplodingOcrEngine(OcrEngine):
    """Fails if ever called — proves OCR is skipped for digital PDFs (req 13)."""

    name = "exploding"

    def recognize(self, image, *, languages=("en",)):
        raise AssertionError("OCR must not run on digital PDFs")


def digital_pdf(path, lines, *, header=None, footer=None, width=595, height=842):
    doc = fitz.open()
    page = doc.new_page(width=width, height=height)
    if header:
        page.insert_text((72, 40), header, fontsize=10)
    for text, x, y in lines:
        page.insert_text((x, y), text, fontsize=11)
    if footer:
        page.insert_text((72, height - 30), footer, fontsize=9)
    doc.save(str(path))
    doc.close()
    return path


def scanned_pdf(path, width=300, height=300):
    doc = fitz.open()
    page = doc.new_page(width=width, height=height)
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, int(width) - 20, int(height) - 20))
    pix.set_rect(pix.irect, (235, 235, 235))
    page.insert_image(fitz.Rect(10, 10, width - 10, height - 10), pixmap=pix)
    doc.save(str(path))
    doc.close()
    return path


def table_pdf(path):
    doc = fitz.open()
    page = doc.new_page(width=400, height=300)
    xs, ys = [50, 200, 350], [50, 120, 190]
    for y in ys:
        page.draw_line((xs[0], y), (xs[-1], y))
    for x in xs:
        page.draw_line((x, ys[0]), (x, ys[-1]))
    grid = [("Fee", "Amount"), ("Processing", "1000")]
    for r in range(2):
        for c in range(2):
            page.insert_text((xs[c] + 8, ys[r] + 30), grid[r][c], fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


# --------------------------------------------------------------------------- #
# 1. PDF analysis: digital / scanned / mixed / empty
# --------------------------------------------------------------------------- #


class TestPdfAnalysis:
    def test_digital_pdf_detected_and_text_extracted(self, tmp_path):
        p = digital_pdf(tmp_path / "d.pdf", [("This is a digital loan agreement body.", 72, 200)])
        doc = OcrIntelligenceEngine(ocr_engine=ExplodingOcrEngine(), detect_regions=False).extract_document(p)
        assert doc.pdf_kind == PdfKind.DIGITAL
        assert doc.status == "ok"
        assert "digital loan agreement" in doc.full_text

    def test_digital_pdf_skips_ocr(self, tmp_path):
        # ExplodingOcrEngine raises if called → passing proves OCR was skipped (req 13).
        p = digital_pdf(tmp_path / "d.pdf", [("Digital text content here for body.", 72, 200)])
        doc = OcrIntelligenceEngine(ocr_engine=ExplodingOcrEngine(), detect_regions=False).extract_document(p)
        assert doc.pages[0].kind == PageKind.DIGITAL

    def test_scanned_pdf_detected_and_ocr_runs(self, tmp_path):
        p = scanned_pdf(tmp_path / "s.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=MockOcrEngine(), detect_regions=False).extract_document(p)
        assert doc.pdf_kind == PdfKind.SCANNED
        assert doc.pages[0].kind == PageKind.SCANNED
        assert "SCANNED" in doc.full_text
        assert {b.ocr_engine for b in doc.pages[0].text_blocks} == {"mock"}

    def test_mixed_pdf_detected(self, tmp_path):
        doc = fitz.open()
        page1 = doc.new_page(width=300, height=300)
        page1.insert_text((40, 150), "Digital first page with selectable text content.", fontsize=11)
        page2 = doc.new_page(width=300, height=300)
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 280, 280))
        pix.set_rect(pix.irect, (230, 230, 230))
        page2.insert_image(fitz.Rect(10, 10, 290, 290), pixmap=pix)
        p = tmp_path / "mixed.pdf"
        doc.save(str(p))
        doc.close()

        result = OcrIntelligenceEngine(ocr_engine=MockOcrEngine(), detect_regions=False).extract_document(p)
        assert result.pdf_kind == PdfKind.MIXED
        kinds = [pg.kind for pg in result.pages]
        assert PageKind.DIGITAL in kinds and PageKind.SCANNED in kinds


# --------------------------------------------------------------------------- #
# 2 + 4. Layout, columns, reading order
# --------------------------------------------------------------------------- #


class TestLayoutAndReadingOrder:
    def test_two_column_reading_order(self, tmp_path):
        lines = []
        for i, y in enumerate(range(150, 470, 30)):
            lines.append((f"LeftLine{i} terms.", 72, y))
            lines.append((f"RightLine{i} rate.", 330, y))
        p = digital_pdf(tmp_path / "2col.pdf", lines)
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        page = doc.pages[0]
        assert len(page.columns) == 2
        texts = [b.text for b in page.reading_order if b.role == BlockRole.BODY]
        # Strong assertion: the ENTIRE left column must be read before the right
        # column begins — not interleaved by row (guards audit H1).
        left = [i for i, t in enumerate(texts) if t.startswith("LeftLine")]
        right = [i for i, t in enumerate(texts) if t.startswith("RightLine")]
        assert left and right
        assert max(left) < min(right)
        # And each column must be top-to-bottom.
        assert left == sorted(left) and right == sorted(right)

    def test_reading_order_is_assigned_and_monotonic(self, tmp_path):
        p = digital_pdf(tmp_path / "ro.pdf", [("Alpha one.", 72, 200), ("Beta two.", 72, 240), ("Gamma three.", 72, 280)])
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        orders = [b.reading_order for b in doc.pages[0].reading_order]
        assert orders == sorted(orders)
        assert all(o >= 0 for o in orders)


# --------------------------------------------------------------------------- #
# 6. Tables
# --------------------------------------------------------------------------- #


class TestTables:
    def test_table_rows_and_cols(self, tmp_path):
        p = table_pdf(tmp_path / "t.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        tables = doc.all_tables
        assert len(tables) == 1
        t = tables[0]
        assert (t.n_rows, t.n_cols) == (2, 2)
        assert t.rows == [["Fee", "Amount"], ["Processing", "1000"]]

    def test_table_text_not_flattened_into_body(self, tmp_path):
        p = table_pdf(tmp_path / "t.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        body_words = " ".join(b.text for b in doc.pages[0].text_blocks if b.role == BlockRole.BODY)
        assert "Processing" not in body_words  # lives in the table, not the body flow


# --------------------------------------------------------------------------- #
# 7. Header / footer repetition
# --------------------------------------------------------------------------- #


class TestHeaderFooter:
    def _multi_page(self, path, n=3):
        doc = fitz.open()
        for i in range(n):
            page = doc.new_page(width=595, height=842)
            page.insert_text((72, 40), "CONFIDENTIAL BANK DOCUMENT", fontsize=10)   # repeated header
            page.insert_text((72, 400), f"Unique body text for page {i} about the loan.", fontsize=11)
            page.insert_text((72, 815), f"Page {i + 1} of {n}", fontsize=9)          # footer page number
            if i == 0:
                page.insert_text((72, 60), "One Time Banner Note", fontsize=10)      # top band, NOT repeated
        doc.save(str(path))
        doc.close()
        return path

    def test_repeated_header_marked_and_split_from_body(self, tmp_path):
        p = self._multi_page(tmp_path / "hf.pdf", n=3)
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        headers = [b.text for pg in doc.pages for b in pg.text_blocks if b.role == BlockRole.HEADER]
        assert any("CONFIDENTIAL BANK DOCUMENT" in h for h in headers)
        # Header text is not merged into body text.
        for pg in doc.pages:
            assert "CONFIDENTIAL BANK DOCUMENT" not in pg.body_text

    def test_non_repeated_top_band_demoted_to_body(self, tmp_path):
        p = self._multi_page(tmp_path / "hf.pdf", n=3)
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        roles = {b.text: b.role for pg in doc.pages for b in pg.text_blocks if "One Time Banner" in b.text}
        assert roles and all(r == BlockRole.BODY for r in roles.values())

    def test_page_number_detected(self, tmp_path):
        p = self._multi_page(tmp_path / "hf.pdf", n=3)
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        page_number_blocks = [b for pg in doc.pages for b in pg.text_blocks if b.role == BlockRole.PAGE_NUMBER]
        assert len(page_number_blocks) >= 3


# --------------------------------------------------------------------------- #
# 8 + 9. Stamps and signatures (OpenCV detectors)
# --------------------------------------------------------------------------- #


@pytest.mark.skipif(cv2 is None, reason="OpenCV not installed")
class TestStampsAndSignatures:
    def test_round_and_rectangular_stamps(self):
        img = np.full((600, 600), 255, np.uint8)
        cv2.circle(img, (150, 150), 70, 0, 3)
        cv2.rectangle(img, (350, 350), (520, 470), 0, 3)
        ctx = PageContext(page_number=1, width=300, height=300, raster=img, raster_scale=2.0)
        kinds = {s.kind for s in OpenCvStampDetector().detect(ctx)}
        assert StampKind.ROUND in kinds
        assert StampKind.RECTANGULAR in kinds

    def test_signature_detected_but_text_rejected(self):
        sig = np.full((600, 600), 255, np.uint8)
        prev = None
        for x in range(120, 460, 6):
            y = 520 + int(28 * np.sin(x / 18.0))
            if prev:
                cv2.line(sig, prev, (x, y), 0, 2)
            prev = (x, y)
        ctx = PageContext(page_number=1, width=300, height=300, raster=sig, raster_scale=2.0)
        assert len(HeuristicSignatureDetector().detect(ctx)) >= 1

        clean = np.full((600, 600), 255, np.uint8)
        cv2.putText(clean, "NORMAL PRINTED TEXT", (60, 540), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2)
        ctx2 = PageContext(page_number=1, width=300, height=300, raster=clean, raster_scale=2.0)
        assert HeuristicSignatureDetector().detect(ctx2) == []

    def test_signature_region_excluded_from_text(self, tmp_path):
        # A signature detector that flags the exact spot of a known word; the engine
        # must drop that word from the text blocks (req 9: never OCR signatures).
        class FixedSignatureDetector(SignatureDetector):
            def detect(self, context):
                return [Signature(bbox=BoundingBox(90, 385, 200, 410), page_number=context.page_number, confidence=0.9)]

        p = digital_pdf(tmp_path / "sig.pdf", [("SIGNHERE", 100, 400), ("Normal body line.", 100, 250)])
        doc = OcrIntelligenceEngine(
            ocr_engine=NullOcrEngine(), signature_detector=FixedSignatureDetector(), detect_regions=True
        ).extract_document(p)
        assert "SIGNHERE" not in doc.pages[0].full_text
        assert len(doc.pages[0].signatures) == 1


# --------------------------------------------------------------------------- #
# 10. Images
# --------------------------------------------------------------------------- #


class TestImages:
    def test_embedded_image_detected_with_metadata(self, tmp_path):
        p = scanned_pdf(tmp_path / "img.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=True).extract_document(p)
        images = doc.pages[0].images
        assert len(images) >= 1
        assert images[0].width > 0 and images[0].height > 0


# --------------------------------------------------------------------------- #
# 11. Language detection (reuses crawler.language_detection)
# --------------------------------------------------------------------------- #


class TestLanguage:
    def test_english_document(self, tmp_path):
        p = digital_pdf(tmp_path / "en.pdf", [("This loan agreement is governed by Indian law.", 72, 200)])
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        assert doc.language == "en"

    def test_hindi_scanned_document(self, tmp_path):
        hindi = [
            OcrWord("ऋण", 0.9, BoundingBox(40, 40, 120, 60), "mock"),
            OcrWord("समझौता", 0.9, BoundingBox(40, 80, 160, 100), "mock"),
            OcrWord("ब्याज", 0.9, BoundingBox(40, 120, 140, 140), "mock"),
        ]
        p = scanned_pdf(tmp_path / "hi.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=MockOcrEngine(hindi), detect_regions=False).extract_document(p)
        assert doc.language == "hi"

    def test_mixed_language_returns_valid_code(self, tmp_path):
        mixed = [
            OcrWord("Loan", 0.9, BoundingBox(40, 40, 120, 60), "mock"),
            OcrWord("ऋण", 0.9, BoundingBox(40, 80, 160, 100), "mock"),
            OcrWord("agreement", 0.9, BoundingBox(40, 120, 200, 140), "mock"),
        ]
        p = scanned_pdf(tmp_path / "mix.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=MockOcrEngine(mixed), detect_regions=False).extract_document(p)
        assert doc.language in {"en", "hi"}


# --------------------------------------------------------------------------- #
# 5 + 12. Output model & confidence
# --------------------------------------------------------------------------- #


class TestOutputModel:
    def test_every_block_has_required_fields(self, tmp_path):
        p = digital_pdf(tmp_path / "o.pdf", [("Loan body content line one here.", 72, 200)])
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        for b in doc.pages[0].text_blocks:
            assert isinstance(b.text, str)
            assert isinstance(b.confidence, float)
            assert isinstance(b.bbox, BoundingBox)
            assert isinstance(b.page_number, int)
            assert isinstance(b.ocr_engine, str)

    def test_confidence_in_range(self, tmp_path):
        p = digital_pdf(tmp_path / "o.pdf", [("Digital text gives full confidence.", 72, 200)])
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        assert 0.0 <= doc.confidence <= 1.0
        assert doc.pages[0].text_blocks[0].confidence == 1.0  # embedded text

    def test_document_is_json_serialisable(self, tmp_path):
        p = table_pdf(tmp_path / "o.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        payload = json.dumps(doc.to_dict())
        assert '"pdf_kind"' in payload and '"tables"' in payload


# --------------------------------------------------------------------------- #
# 3 + 15. Pluggable OCR backends
# --------------------------------------------------------------------------- #


class TestPluggability:
    def test_abstract_engine_cannot_be_instantiated(self):
        with pytest.raises(TypeError):
            OcrEngine()  # abstract

    def test_registry_resolves_known_engines(self):
        assert isinstance(get_engine("tesseract"), TesseractEngine)
        assert isinstance(get_engine("null"), NullOcrEngine)

    def test_unknown_engine_raises(self):
        with pytest.raises(OcrEngineUnavailable):
            get_engine("does-not-exist")

    def test_future_plugins_report_unavailable(self):
        # EasyOCR / PaddleOCR are not installed → unavailable, and recognising raises.
        assert EasyOcrEngine().is_available() is False
        assert PaddleOcrEngine().is_available() is False
        with pytest.raises(OcrEngineUnavailable):
            EasyOcrEngine().recognize(np.zeros((10, 10), np.uint8))

    def test_custom_engine_can_be_registered_and_used(self, tmp_path):
        register_engine("mock-reg", MockOcrEngine)
        engine = get_engine("mock-reg")
        assert isinstance(engine, MockOcrEngine)
        p = scanned_pdf(tmp_path / "s.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=engine, detect_regions=False).extract_document(p)
        assert "SCANNED" in doc.full_text

    def test_default_engine_is_cached(self):
        assert get_default_engine() is get_default_engine()


# --------------------------------------------------------------------------- #
# 14. Error handling & degradation
# --------------------------------------------------------------------------- #


class TestErrorHandling:
    def test_corrupted_pdf(self, tmp_path):
        p = tmp_path / "bad.pdf"
        p.write_bytes(b"%PDF-1.4 this is not really a pdf at all")
        doc = OcrIntelligenceEngine().extract_document(p)
        assert doc.status == "corrupted"
        assert doc.pdf_kind == PdfKind.CORRUPTED

    def test_missing_file_does_not_crash(self):
        doc = OcrIntelligenceEngine().extract_document("does/not/exist.pdf")
        assert doc.status in {"corrupted", "error"}

    def test_encrypted_pdf(self, tmp_path):
        d = fitz.open()
        page = d.new_page()
        page.insert_text((72, 100), "secret loan terms that need a password", fontsize=12)
        p = tmp_path / "enc.pdf"
        d.save(str(p), encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
        d.close()
        doc = OcrIntelligenceEngine().extract_document(p)
        assert doc.status == "encrypted"
        assert doc.pdf_kind == PdfKind.ENCRYPTED

    def test_blank_page(self, tmp_path):
        d = fitz.open()
        d.new_page(width=300, height=300)
        p = tmp_path / "blank.pdf"
        d.save(str(p))
        d.close()
        doc = OcrIntelligenceEngine(detect_regions=False).extract_document(p)
        assert doc.status == "empty"
        assert doc.pages[0].kind == PageKind.BLANK

    def test_rotated_page(self, tmp_path):
        d = fitz.open()
        page = d.new_page(width=595, height=842)
        page.set_rotation(90)
        page.insert_text((72, 120), "Rotated digital loan agreement content for testing.", fontsize=12)
        p = tmp_path / "rot.pdf"
        d.save(str(p))
        d.close()
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        assert doc.status == "ok"
        assert doc.pages[0].rotation == 90
        assert doc.full_text.strip()

    def test_low_resolution_scan_degrades_gracefully(self, tmp_path):
        # A tiny scanned page with an OCR backend that finds nothing → empty text, no crash.
        p = scanned_pdf(tmp_path / "lowres.pdf", width=80, height=80)
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        assert isinstance(doc, OcrDocument)
        assert doc.status in {"ok", "empty"}


# --------------------------------------------------------------------------- #
# 17. Frozen-pipeline integration: legacy ocr_pdf preserved
# --------------------------------------------------------------------------- #


class TestBackwardCompatibility:
    def test_legacy_ocr_pdf_still_exported(self):
        assert callable(ocr_pdf)

    def test_pipeline_imports_unchanged(self):
        import crawler.pipelines as pipelines

        assert hasattr(pipelines, "ocr_pdf")


# --------------------------------------------------------------------------- #
# Audit-fix regressions (H1, H2, M1, M2, M3, M4, M5)
# --------------------------------------------------------------------------- #


def _two_column_with_heading_pdf(path):
    """Real-world shape: two-column body, a full-width section heading splitting
    section A from section B (e.g. a T&C / MITC page)."""
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 40), "LENDER NAME LIMITED", fontsize=9)  # genuine header
    for i, y in enumerate((200, 230, 260)):
        page.insert_text((72, y), f"LEFTA{i} clause text.", fontsize=11)
        page.insert_text((330, y), f"RIGHTA{i} clause text.", fontsize=11)
    page.insert_text(
        (72, 430),
        "SECTION B IMPORTANT TERMS SPANNING THE ENTIRE WIDTH OF THE PAGE ACROSS BOTH COLUMNS",
        fontsize=11,
    )
    for i, y in enumerate((470, 500)):
        page.insert_text((72, y), f"LEFTB{i} clause text.", fontsize=11)
        page.insert_text((330, y), f"RIGHTB{i} clause text.", fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


class TestH1ReadingOrderNeverRegresses:
    def test_full_width_heading_does_not_collapse_columns(self, tmp_path):
        p = _two_column_with_heading_pdf(tmp_path / "h.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        # The full-width heading must NOT defeat column detection (the original bug).
        assert len(doc.pages[0].columns) == 2

    def test_reading_order_columns_then_heading_then_next_section(self, tmp_path):
        p = _two_column_with_heading_pdf(tmp_path / "h.pdf")
        doc = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        texts = [b.text for b in doc.pages[0].reading_order if b.role == BlockRole.BODY]

        def pos(prefix):
            return next(i for i, t in enumerate(texts) if t.startswith(prefix))

        # Section A: whole left column, then whole right column (no interleave).
        assert pos("LEFTA0") < pos("LEFTA1") < pos("LEFTA2") < pos("RIGHTA0")
        assert pos("RIGHTA0") < pos("RIGHTA1") < pos("RIGHTA2")
        # The spanning heading is read after section A and before section B.
        heading = next(i for i, t in enumerate(texts) if t.startswith("SECTION B IMPORTANT"))
        assert pos("RIGHTA2") < heading < pos("LEFTB0")
        # Section B again column-by-column.
        assert pos("LEFTB0") < pos("LEFTB1") < pos("RIGHTB0")

    def test_single_full_width_footer_does_not_interleave_columns(self, tmp_path):
        # A full-width footer line must not collapse a two-column body (regression).
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        for i, y in enumerate(range(200, 380, 30)):
            page.insert_text((72, y), f"LCOL{i} text.", fontsize=11)
            page.insert_text((330, y), f"RCOL{i} text.", fontsize=11)
        page.insert_text((72, 815), "This is a full width footer line spanning the whole page width.", fontsize=9)
        p = tmp_path / "f.pdf"
        doc.save(str(p))
        doc.close()
        result = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        texts = [b.text for b in result.pages[0].reading_order if b.role == BlockRole.BODY]
        left = [i for i, t in enumerate(texts) if t.startswith("LCOL")]
        right = [i for i, t in enumerate(texts) if t.startswith("RCOL")]
        assert left and right and max(left) < min(right)


class TestH2NoRasterForDigital:
    def test_digital_page_not_rendered_by_default(self, tmp_path, monkeypatch):
        renders = {"n": 0}
        orig = _pdf_analyzer_mod.PdfAnalyzer.render_gray
        monkeypatch.setattr(
            _pdf_analyzer_mod.PdfAnalyzer, "render_gray",
            lambda self, page: (renders.__setitem__("n", renders["n"] + 1), orig(self, page))[1],
        )
        p = digital_pdf(tmp_path / "d.pdf", [("Pure digital text body content here.", 72, 200)])
        OcrIntelligenceEngine(ocr_engine=NullOcrEngine()).extract_document(p)  # default detect_regions=True
        assert renders["n"] == 0

    def test_digital_region_detection_is_opt_in(self, tmp_path, monkeypatch):
        renders = {"n": 0}
        orig = _pdf_analyzer_mod.PdfAnalyzer.render_gray
        monkeypatch.setattr(
            _pdf_analyzer_mod.PdfAnalyzer, "render_gray",
            lambda self, page: (renders.__setitem__("n", renders["n"] + 1), orig(self, page))[1],
        )
        p = digital_pdf(tmp_path / "d.pdf", [("Pure digital text body content here.", 72, 200)])
        OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions_on_digital=True).extract_document(p)
        assert renders["n"] == 1


@pytest.mark.skipif(cv2 is None, reason="OpenCV not installed")
class TestM1ScannedTables:
    def _ruled_raster(self):
        img = np.full((300, 400), 255, np.uint8)
        for y in (50, 120, 190):
            cv2.line(img, (50, y), (350, y), 0, 2)
        for x in (50, 200, 350):
            cv2.line(img, (x, 50), (x, 190), 0, 2)
        words = [
            OcrWord("Fee", 1.0, BoundingBox(60, 75, 95, 95), "mock"),
            OcrWord("Amount", 1.0, BoundingBox(210, 75, 260, 95), "mock"),
            OcrWord("Processing", 1.0, BoundingBox(60, 145, 120, 165), "mock"),
            OcrWord("1000", 1.0, BoundingBox(210, 145, 250, 165), "mock"),
        ]
        return PageContext(page_number=1, width=400, height=300, words=words, raster=img, raster_scale=1.0)

    def test_opencv_line_extractor_detects_grid(self):
        tables = OpenCvLineTableExtractor().extract(self._ruled_raster())
        assert len(tables) == 1
        assert (tables[0].n_rows, tables[0].n_cols) == (2, 2)
        assert tables[0].rows == [["Fee", "Amount"], ["Processing", "1000"]]
        assert tables[0].detector == "opencv_lines"

    def test_composite_falls_through_to_opencv_when_no_vector_lines(self):
        ctx = self._ruled_raster()  # no vector drawings, only a raster
        composite = CompositeTableExtractor([VectorGridTableExtractor(), OpenCvLineTableExtractor()])
        tables = composite.extract(ctx)
        assert len(tables) == 1 and tables[0].detector == "opencv_lines"


class TestM2StampText:
    def test_stamp_text_is_ocred_and_preserved(self, tmp_path):
        class FixedStampDetector(StampDetector):
            def detect(self, context):
                return [Stamp(bbox=BoundingBox(20, 20, 120, 120), page_number=context.page_number)]

        p = scanned_pdf(tmp_path / "s.pdf")  # scanned ⇒ raster rendered
        ocr = MockOcrEngine([OcrWord("APPROVED", 0.95, BoundingBox(0, 0, 60, 20), "mock")])
        doc = OcrIntelligenceEngine(
            ocr_engine=ocr, stamp_detector=FixedStampDetector(), detect_regions=True
        ).extract_document(p)
        assert doc.pages[0].stamps
        assert "APPROVED" in doc.pages[0].stamps[0].text  # text preserved separately (M2)


class TestM3TableInReadingOrder:
    def test_table_positioned_between_intro_and_outro(self, tmp_path):
        doc = fitz.open()
        page = doc.new_page(width=400, height=400)
        page.insert_text((50, 40), "INTRO line before the table.", fontsize=11)
        xs, ys = [50, 200, 350], [120, 180, 240]
        for y in ys:
            page.draw_line((xs[0], y), (xs[-1], y))
        for x in xs:
            page.draw_line((x, ys[0]), (x, ys[-1]))
        for r in range(2):
            for c in range(2):
                page.insert_text((xs[c] + 8, ys[r] + 25), f"r{r}c{c}", fontsize=10)
        page.insert_text((50, 320), "OUTRO line after the table.", fontsize=11)
        p = tmp_path / "m3.pdf"
        doc.save(str(p))
        doc.close()

        result = OcrIntelligenceEngine(ocr_engine=NullOcrEngine(), detect_regions=False).extract_document(p)
        pg = result.pages[0]
        assert len(pg.tables) == 1
        table = pg.tables[0]
        intro = next(b.reading_order for b in pg.reading_order if b.text.startswith("INTRO"))
        outro = next(b.reading_order for b in pg.reading_order if b.text.startswith("OUTRO"))
        assert table.reading_order >= 0
        assert intro < table.reading_order < outro


class TestM4NeverCrash:
    def test_failing_page_yields_error_page_not_crash(self, tmp_path):
        class BoomLayout(LayoutAnalyzer):
            def analyze(self, context):
                raise RuntimeError("layout boom")

        doc = fitz.open()
        for _ in range(2):
            page = doc.new_page(width=300, height=300)
            page.insert_text((40, 150), "Digital text content for this page body.", fontsize=11)
        p = tmp_path / "boom.pdf"
        doc.save(str(p))
        doc.close()

        result = OcrIntelligenceEngine(
            ocr_engine=NullOcrEngine(), layout_analyzer=BoomLayout(), detect_regions=False
        ).extract_document(p)
        # Did not raise; both pages degraded to ERROR.
        assert isinstance(result, OcrDocument)
        assert result.page_count == 2
        assert all(pg.kind == PageKind.ERROR for pg in result.pages)


class TestM5ScanWithWatermark:
    def test_big_image_with_tiny_text_is_scanned_not_digital(self, tmp_path):
        doc = fitz.open()
        page = doc.new_page(width=300, height=300)
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 295, 295))
        pix.set_rect(pix.irect, (230, 230, 230))
        page.insert_image(fitz.Rect(2, 2, 298, 298), pixmap=pix)
        page.insert_text((6, 14), "WATERMARK", fontsize=8)  # tiny text under a full-page image
        p = tmp_path / "wm.pdf"
        doc.save(str(p))
        doc.close()

        ocr = MockOcrEngine([OcrWord("REALSCANTEXT", 0.9, BoundingBox(40, 40, 200, 60), "mock")])
        result = OcrIntelligenceEngine(ocr_engine=ocr, detect_regions=False).extract_document(p)
        assert result.pages[0].kind == PageKind.SCANNED          # not misclassified DIGITAL (M5)
        assert "REALSCANTEXT" in result.full_text                # OCR actually ran

    def test_big_image_with_substantial_text_stays_digital(self, tmp_path):
        doc = fitz.open()
        page = doc.new_page(width=300, height=300)
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 295, 295))
        pix.set_rect(pix.irect, (245, 245, 245))
        page.insert_image(fitz.Rect(2, 2, 298, 298), pixmap=pix)
        for i, y in enumerate(range(40, 280, 14)):
            page.insert_text((10, y), f"Real digital sentence number {i} with plenty of words.", fontsize=8)
        p = tmp_path / "digimg.pdf"
        doc.save(str(p))
        doc.close()

        result = OcrIntelligenceEngine(ocr_engine=ExplodingOcrEngine(), detect_regions=False).extract_document(p)
        assert result.pages[0].kind == PageKind.DIGITAL          # text-rich page stays digital
