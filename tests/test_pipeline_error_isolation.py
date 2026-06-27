"""Tests that pipeline failures are isolated to the current item."""

import os
from unittest.mock import MagicMock

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import crawler.pipelines as pipelines


def test_pipeline_catches_exception_and_continues(monkeypatch):
    pipeline = pipelines.DocumentPipeline()
    pipeline.db = MagicMock()
    item = {"pdf": "https://example.com/doc.pdf"}

    monkeypatch.setattr(pipeline, "_process_pdf_item", MagicMock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(pipelines, "log_event", MagicMock())

    result = pipeline.process_item(item, None)

    assert result is item
    pipeline.db.rollback.assert_called_once()
    pipelines.log_event.assert_called_once()


def test_pipeline_handles_none_item_gracefully(monkeypatch):
    pipeline = pipelines.DocumentPipeline()
    pipeline.db = MagicMock()
    monkeypatch.setattr(pipelines, "log_event", MagicMock())

    result = pipeline.process_item(None, None)

    assert result is None
    pipeline.db.rollback.assert_called_once()
    pipelines.log_event.assert_called_once()


def test_pipeline_recovers_after_failed_item(monkeypatch):
    pipeline = pipelines.DocumentPipeline()
    pipeline.db = MagicMock()
    calls = []

    def fake_process_pdf(item):
        calls.append(item["pdf"])
        if item.get("should_fail"):
            raise RuntimeError("bad pdf")
        item["processed"] = True

    monkeypatch.setattr(pipeline, "_process_pdf_item", fake_process_pdf)
    monkeypatch.setattr(pipelines, "log_event", MagicMock())

    first = {"pdf": "https://example.com/one.pdf"}
    bad = {"pdf": "https://example.com/bad.pdf", "should_fail": True}
    third = {"pdf": "https://example.com/three.pdf"}

    assert pipeline.process_item(first, None)["processed"] is True
    assert pipeline.process_item(bad, None) is bad
    assert pipeline.process_item(third, None)["processed"] is True
    assert calls == [first["pdf"], bad["pdf"], third["pdf"]]
