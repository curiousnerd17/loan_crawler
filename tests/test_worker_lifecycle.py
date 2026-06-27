"""Tests for worker error handling and graceful shutdown behavior."""

import os
import signal
import subprocess
from unittest.mock import MagicMock

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

import worker


def test_shutdown_flag_initially_false(monkeypatch):
    monkeypatch.setattr(worker, "_shutdown_requested", False)
    assert worker._shutdown_requested is False


def test_request_shutdown_sets_flag(monkeypatch):
    monkeypatch.setattr(worker, "_shutdown_requested", False)
    worker._request_shutdown(signal.SIGTERM, None)
    assert worker._shutdown_requested is True


def test_run_once_returns_false_when_no_jobs(monkeypatch):
    mock_db = MagicMock()
    mock_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = None
    monkeypatch.setattr(worker, "SessionLocal", MagicMock(return_value=mock_db))

    result = worker.run_once()

    assert result is False
    mock_db.close.assert_called_once()


def test_run_once_handles_db_error_gracefully(monkeypatch):
    monkeypatch.setattr(worker, "SessionLocal", MagicMock(side_effect=Exception("DB connection failed")))

    result = worker.run_once()

    assert result is False


def test_run_once_handles_subprocess_timeout(monkeypatch):
    mock_db = MagicMock()
    mock_job = MagicMock()
    mock_job.id = 1
    mock_job.start_url = "https://example.com"
    mock_job.status = "pending"
    mock_job.request = {}
    mock_db.query.return_value.filter.return_value.order_by.return_value.first.return_value = mock_job
    monkeypatch.setattr(worker, "SessionLocal", MagicMock(return_value=mock_db))
    monkeypatch.setattr(
        worker.subprocess,
        "run",
        MagicMock(side_effect=subprocess.TimeoutExpired(cmd="main.py", timeout=3600)),
    )

    result = worker.run_once()

    assert result is True
    assert mock_job.status == "failed"
    assert "timed out" in mock_job.error_message
    mock_db.close.assert_called_once()
