import types
from pathlib import Path

import numpy as np

import crawler.ocr as ocr_mod


class FakeImage:
    def convert(self, mode):
        return self

    def __array__(self, dtype=None):
        return np.zeros((2, 2, 3), dtype=np.uint8)


class FakePixmap:
    def tobytes(self, fmt):
        return b"dummy"


class FakePage:
    def get_pixmap(self, dpi=200):
        return FakePixmap()


def fake_fitz_open(path):
    # two pages
    return [FakePage(), FakePage()]


def test_paddle_singleton(monkeypatch):
    # Reset cached instance and enable paddle
    monkeypatch.setattr(ocr_mod, "_paddle_ocr_instance", None, raising=False)
    monkeypatch.setattr(ocr_mod, "_PADDLE_AVAILABLE", True, raising=False)

    class FakePaddleOCR:
        instances = 0

        def __init__(self, *args, **kwargs):
            FakePaddleOCR.instances += 1

        def ocr(self, arr, cls=False):
            return [[[None, ["hello"]]]]

    monkeypatch.setattr(ocr_mod, "PaddleOCR", FakePaddleOCR, raising=False)
    monkeypatch.setattr(ocr_mod, "fitz", types.SimpleNamespace(open=fake_fitz_open))
    monkeypatch.setattr("PIL.Image.open", lambda fp: FakeImage())

    res1 = ocr_mod.ocr_pdf(Path("dummy.pdf"))
    assert "hello" in res1
    assert FakePaddleOCR.instances == 1

    # second call should reuse same PaddleOCR instance
    res2 = ocr_mod.ocr_pdf(Path("dummy2.pdf"))
    assert FakePaddleOCR.instances == 1


def test_tesseract_fallback(monkeypatch):
    monkeypatch.setattr(ocr_mod, "_paddle_ocr_instance", None, raising=False)
    monkeypatch.setattr(ocr_mod, "_PADDLE_AVAILABLE", False, raising=False)
    monkeypatch.setattr(ocr_mod, "_TESSERACT_AVAILABLE", True, raising=False)

    monkeypatch.setattr(ocr_mod, "fitz", types.SimpleNamespace(open=fake_fitz_open))
    monkeypatch.setattr("PIL.Image.open", lambda fp: FakeImage())

    monkeypatch.setattr(
        ocr_mod, "pytesseract", types.SimpleNamespace(image_to_string=lambda img: "tess_text"), raising=False
    )

    out = ocr_mod.ocr_pdf(Path("dummy.pdf"))
    # two pages -> two occurrences
    assert out.count("tess_text") == 2
