from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone

logger = logging.getLogger(__name__)
_shutdown_requested = False
models = None
SessionLocal = None
init_db = None


def _get_models():
    global models
    if models is None:
        from database import models as db_models

        models = db_models
    return models


def _get_session_local():
    global SessionLocal
    if SessionLocal is None:
        from database.session import SessionLocal as session_local

        SessionLocal = session_local
    return SessionLocal


def _get_init_db():
    global init_db
    if init_db is None:
        from database.session import init_db as init_database

        init_db = init_database
    return init_db


def _command_for_job(job) -> list[str]:
    request = job.request or {}
    command = [sys.executable, "main.py", "--max-pages", str(request.get("max_pages", 250))]
    if job.start_url:
        command.extend(["--start-url", job.start_url])
    elif request.get("category"):
        command.extend(["--category", request["category"]])
    return command


def _request_shutdown(signum, frame) -> None:
    global _shutdown_requested
    logger.info("Worker received signal %s, shutting down after current job...", signum)
    _shutdown_requested = True


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-5.5s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def run_once() -> bool:
    db = None
    job = None
    try:
        db_models = _get_models()
        session_local = _get_session_local()
        db = session_local()
        job = (
            db.query(db_models.CrawlJob)
            .filter(db_models.CrawlJob.status == "pending")
            .order_by(db_models.CrawlJob.created_at.asc())
            .first()
        )
        if not job:
            return False

        job.status = "running"
        db.commit()
        logger.info("Starting crawl job %s for %s", job.id, job.start_url)
        result = subprocess.run(_command_for_job(job), check=False, timeout=3600)
        job.status = "completed" if result.returncode == 0 else "failed"
        job.error_message = None if result.returncode == 0 else f"crawler exited with {result.returncode}"
        job.finished_at = datetime.now(timezone.utc)
        db.commit()
        logger.info("Crawl job %s finished with status=%s", job.id, job.status)
        return True
    except subprocess.TimeoutExpired:
        logger.exception("Crawl job timed out")
        if db is not None and job is not None:
            try:
                job.status = "failed"
                job.error_message = "job timed out after 3600s"
                job.finished_at = datetime.now(timezone.utc)
                db.commit()
            except Exception:
                logger.exception("Failed to mark timed-out job as failed")
        return True
    except Exception:
        logger.exception("Error processing crawl job")
        if db is not None:
            try:
                db.rollback()
            except Exception:
                logger.exception("Failed to roll back worker transaction")
        return False
    finally:
        if db is not None:
            db.close()


def main() -> None:
    configure_logging()
    _get_init_db()()
    signal.signal(signal.SIGINT, _request_shutdown)
    signal.signal(signal.SIGTERM, _request_shutdown)

    poll_seconds = int(os.getenv("WORKER_POLL_SECONDS", "10"))
    logger.info("Worker started, polling every %ds", poll_seconds)

    while not _shutdown_requested:
        try:
            worked = run_once()
            if not worked:
                time.sleep(poll_seconds)
        except Exception:
            logger.exception("Unexpected error in worker loop")
            time.sleep(poll_seconds)

    logger.info("Worker shutting down")


if __name__ == "__main__":
    main()
