"""Tests for crawler startup arguments and shutdown signal wiring."""

import signal
from unittest.mock import MagicMock

import main


def test_main_parses_args_without_error():
    args = main.parse_args([])
    assert args.max_pages == 250
    assert args.start_url is None
    assert args.category is None


def test_main_parses_custom_args():
    args = main.parse_args(["--start-url", "https://example.com", "--max-pages", "50"])
    assert args.start_url == "https://example.com"
    assert args.max_pages == 50


def test_shutdown_handler_calls_process_stop(monkeypatch):
    process = MagicMock()
    handlers = {}

    def fake_signal(signum, handler):
        handlers[signum] = handler

    monkeypatch.setattr(main.signal, "signal", fake_signal)
    main.install_shutdown_handlers(process)

    handlers[signal.SIGTERM](signal.SIGTERM, None)

    process.stop.assert_called_once()
