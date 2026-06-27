from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from database import models

LOG_DIR = Path("storage/logs")
LOG_DIR.mkdir(parents=True, exist_ok=True)


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "message": record.getMessage(),
            "component": getattr(record, "component", record.name),
        }
        details = getattr(record, "details", None)
        if details is not None:
            payload["details"] = details
        return json.dumps(payload, ensure_ascii=True, default=str)


def get_logger(name: str = "loan_crawler") -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = logging.FileHandler(LOG_DIR / "crawler.jsonl", encoding="utf-8")
    handler.setFormatter(JsonLineFormatter())
    logger.addHandler(handler)
    stream = logging.StreamHandler()
    stream.setFormatter(JsonLineFormatter())
    logger.addHandler(stream)
    return logger


def log_event(
    db: Session | None,
    event_type: str,
    message: str,
    *,
    crawl_job_id: int | None = None,
    severity: str = "INFO",
    component: str = "crawler",
    details: dict[str, Any] | None = None,
    commit: bool = True,
) -> None:
    """Emit a structured log line and (optionally) persist a ``CrawlLog`` row.

    ``commit`` defaults to ``True`` for backward compatibility.  Callers that
    emit several events while building a single transaction (e.g. the document
    pipeline) pass ``commit=False`` and commit once at the end, avoiding a
    separate round-trip per log line.
    """
    logger = get_logger(component)
    logger.log(
        getattr(logging, severity.upper(), logging.INFO),
        message,
        extra={"component": component, "details": details or {}},
    )
    if db is None:
        return
    db.add(
        models.CrawlLog(
            crawl_job_id=crawl_job_id,
            event_type=event_type,
            severity=severity.upper(),
            component=component,
            message=message,
            details=details or {},
        )
    )
    if commit:
        db.commit()
