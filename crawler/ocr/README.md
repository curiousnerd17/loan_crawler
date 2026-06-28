# OCR Intelligence Engine (`crawler/ocr/`)

A **loan-document** OCR engine for Indian banking / NBFC PDFs. It does **not**
maximise raw OCR text — it preserves *document structure* (headers, footers,
columns, tables, stamps, signatures, images, reading order) so that Clause,
Financial, Risk and Knowledge-Graph modules consume typed objects, never raw OCR
strings.

> The legacy `ocr_pdf(path) -> str` helper used by the frozen crawler pipeline is
> preserved unchanged in `__init__.py`. The new engine is **additive**.

---

## Architecture

Clean architecture with one orchestrator and small, single-responsibility,
**injectable** collaborators (no god class). The orchestrator depends only on
abstract interfaces (`interfaces.py`).

```
                         OcrIntelligenceEngine            (engine.py — orchestrator)
                                   │  depends only on interfaces (DI)
   ┌───────────────┬──────────────┼──────────────┬───────────────┬──────────────┐
PdfAnalyzer    OcrEngine     LayoutAnalyzer  TableExtractor  Region detectors  ReadingOrderResolver
(pdf_analyzer) (engines.py)  (layout.py)     (tables.py)     (regions.py)      (reading_order.py)
 digital/scan   Tesseract     lines→blocks    vector-grid      images/stamps/    columns→order
 classify+      Null/EasyOCR/ header/footer   rows×cols        signatures        + side notes
 render         Paddle/custom columns                          (OpenCV)
```

| File | Responsibility |
|------|----------------|
| `models.py` | The output model (requirement 12): `OcrDocument → OcrPage → TextBlock/Table/Stamp/Signature/ImageRegion`, all `to_dict()`-able. |
| `interfaces.py` | `OcrEngine` + `LayoutAnalyzer`/`TableExtractor`/`StampDetector`/`SignatureDetector`/`ImageDetector` ABCs and the neutral `PageContext`. |
| `pdf_analyzer.py` | Opens PDFs (encrypted/corrupted handling), classifies digital/scanned/mixed, builds `PageContext` (words, drawings, image info, raster). |
| `engines.py` | `TesseractEngine` (active), `NullOcrEngine` (degradation), `EasyOcrEngine`/`PaddleOcrEngine` (future plugins), registry + factory. |
| `layout.py` | Line grouping, x-gap splitting, multi-column detection, header/footer/page-number tagging. |
| `reading_order.py` | Deterministic reading order (header→columns→footer; side notes; tables by position). |
| `tables.py` | `VectorGridTableExtractor` (digital, vector lines) + `OpenCvLineTableExtractor` (scanned, raster lines) + `CompositeTableExtractor`. |
| `regions.py` | Embedded images (PyMuPDF) + stamps/signatures (OpenCV). |
| `engine.py` | Orchestration, cross-page header/footer confirmation, language, confidence, error handling, default-engine cache. |

---

## OCR flow

```
extract_document(path)
  ├─ PdfAnalyzer.open(path)            → encrypted? corrupted?  → degraded OcrDocument
  ├─ classify_document()              → DIGITAL | SCANNED | MIXED | EMPTY  (+ per-page kind)
  └─ per page (independent, defensive):
        digital → words from PyMuPDF text layer   (NO OCR — requirement 13)
        scanned → render raster → OcrEngine.recognize() → words scaled to points
        ├─ LayoutAnalyzer   → role-tagged line blocks + columns
        ├─ TableExtractor   → tables (their text suppressed from body)
        ├─ Region detectors → images / stamps / signatures (signature text suppressed)
        └─ ReadingOrderResolver → reading_order index per block
  ├─ confirm repeated headers/footers across pages
  └─ aggregate language (reuses crawler.language_detection) + confidence → OcrDocument
```

Coordinates: **everything is in PDF points** (top-left origin). OCR pixel boxes are
scaled back to points using the render scale, so the whole document shares one
coordinate system.

---

## Extension points

* **New OCR backend** — subclass `OcrEngine`, implement `recognize()`/`is_available()`,
  then `register_engine("name", Factory)` or inject it:
  `OcrIntelligenceEngine(ocr_engine=MyEngine())`. Nothing downstream changes
  (requirement 3). EasyOCR and PaddleOCR adapters already ship as examples.
* **Smarter tables** — implement `TableExtractor` (e.g. borderless/alignment or a
  vision model) and inject it. The vector-grid detector stays as the default.
* **Better stamps/signatures** — implement the detector interfaces (e.g. a trained
  model) and inject; the OpenCV heuristics are the defaults.
* **Layout / reading order** — `LayoutAnalyzer` and `ReadingOrderResolver` are
  likewise replaceable.

---

## Performance decisions

* **OCR is skipped for digital pages** — embedded text is read directly; OCR runs
  only on scanned pages (requirements 1, 13).
* **Pages are processed independently** with no shared mutable state, so the per-page
  loop is a drop-in for parallel execution (e.g. a process pool). It is kept
  **sequential by default** because a PyMuPDF `Document`/`Page` is not safe to share
  across threads — parallelism should be at the *document* level (one worker per
  PDF), which fits the crawler's existing per-document threading.
* **Bounded memory** — rasters are rendered at a fixed DPI (200), grayscale, one page
  at a time, and released with the page. **Digital pages are not rendered** (text is
  read from the layer); a raster is produced only for *scanned* pages, or for digital
  pages when `detect_regions_on_digital=True` is explicitly set. Image detection on
  digital pages still works (it uses embedded-image descriptors, no raster).
* The default engine is cached process-wide (`get_default_engine()`).

---

## Limitations (known, by design)

* **Ruled tables** are detected on both digital (vector lines) and scanned (OpenCV
  raster lines) pages. **Borderless tables** (no ruling lines) are still not
  detected — that needs an alignment-clustering or vision detector, which plugs in
  via the `TableExtractor` interface. Merged cells (row/col spans) are flattened
  into a dense grid.
* **Signature detection is heuristic** (sparse-stroke continuity). It is tuned to
  avoid false-positives on printed text but is not a trained classifier; replace via
  the `SignatureDetector` interface for higher recall.
* **Stamp text** is OCR'd from the stamp region by default (`ocr_stamps=True`) and
  stored on `Stamp.text`, separate from body text. Image-region OCR (`ocr_images`)
  remains off by default.
* **Stamp/signature precision** depends on the OpenCV heuristics; on dense forms
  they can mis-flag bordered boxes. Tune thresholds or inject trained detectors.
* Reading order assumes rectangular column layouts (typical for KFS/MITC/loan
  agreements); free-form magazine layouts are out of scope.
* Language detection reuses `crawler.language_detection` (script-ratio heuristic when
  `langdetect` is absent), supporting English/Hindi and other Indic scripts.

---

## Usage

```python
from crawler.ocr import extract_document          # process-wide default engine
doc = extract_document("storage/raw/kfs.pdf")
doc.status            # "ok" | "empty" | "encrypted" | "corrupted" | "error"
doc.pdf_kind          # PdfKind.DIGITAL | SCANNED | MIXED | ...
doc.language          # "en" | "hi" | ...
for page in doc.pages:
    page.reading_order      # list[TextBlock] in reading order
    page.tables             # list[Table]  (structured rows/cells)
    page.stamps, page.signatures, page.images
payload = doc.to_dict()     # fully JSON-serialisable
```

Custom backend / collaborators:

```python
from crawler.ocr import OcrIntelligenceEngine, TesseractEngine
engine = OcrIntelligenceEngine(ocr_engine=TesseractEngine(), languages=("en", "hi"))
doc = engine.extract_document(path)
```

## Integration with the frozen pipeline

This phase is **additive and non-invasive**: the engine is exposed from
`crawler.ocr` and is ready to be consumed by the next phase (Clause Intelligence)
inside the pipeline's existing `_analyze_document` stage. The frozen pipeline,
downloader, discovery and classification interfaces are untouched, and the legacy
`ocr_pdf` text path the pipeline currently calls is preserved verbatim.
