
# Production Readiness Audit

Date: 2026-06-13

Scope
------
Full repository audit. Focus: production blockers only (no code changes recommended here).

Methodology
-----------
- Static review of core files (API, pipeline, crawler, DB models, Dockerfiles, vector/indexer, monitoring, worker). See inline references to source files where relevant.
- Enumerated issues by category, assigned severity (P0/P1/P2), described impact, recommended fix, and estimated effort.

Executive summary (top P0 items)
---------------------------------
1. Missing authentication/authorization + open `POST /crawl` endpoint → P0. High risk of abuse/SSRF/resource exhaustion.
2. No documented backups or DR for Postgres, Qdrant, and file storage → P0. High risk of unrecoverable data loss.
3. Blocking heavy work in-process (embeddings, Qdrant upserts, OCR) executed synchronously in the pipeline → P0. Causes crawler throughput collapse and instability under load.
4. Inadequate concurrency/transactional upsert semantics on document creation and versioning → P0. Data races / duplicate records possible at scale.

Detailed findings
------------------

1) Scalability issues
---------------------

- Issue: Synchronous heavy processing (embedding, Qdrant upsert, model load) executed inline in the Scrapy pipeline and API worker.
  - Files: [crawler/pipelines.py](crawler/pipelines.py), [vector/indexer.py](vector/indexer.py), [vector/encoder.py](vector/encoder.py), [vector/qdrant_client.py](vector/qdrant_client.py)
  - Severity: P0
  - Impact: Single document processing (embedding + upsert) can take seconds-to-minutes, blocking the pipeline and starving Scrapy reactor/threads and workers. Memory and CPU pressure from loading sentence-transformers and models.
  - Recommended fix: Decouple heavy tasks from the ingestion pipeline via an at-least-once durable queue (Redis/RabbitMQ/Kafka + worker pool). Pipeline should persist minimal metadata and enqueue indexing/embedding tasks. Provide a reindex/backfill process.
  - Estimated effort: 1–3 weeks (design + implementation + testing + rollout).

- Issue: File hashing and OCR done synchronously and potentially repeatedly; `file_sha256` reads full file in Python; `ocr_pdf` loads large dependencies.
  - Files: [crawler/fingerprint.py](crawler/fingerprint.py), [crawler/ocr.py](crawler/ocr.py)
  - Severity: P1
  - Impact: CPU and I/O heavy; can slow worker processes when processing many files concurrently.
  - Recommended fix: keep as background tasks or run in dedicated pool; use streamed hashing libraries if needed; ensure worker pool size tuned to available CPU.
  - Estimated effort: 2–5 days.

- Issue: No work queue for failed vector indexing (no retry/backfill pattern).
  - Files: [crawler/pipelines.py](crawler/pipelines.py), [vector/qdrant_client.py](vector/qdrant_client.py)
  - Severity: P1
  - Impact: Vectors lost when Qdrant/encoder fails; search quality suffers.
  - Recommended fix: persist indexing tasks and implement retry/backfill with dead-letter queue and monitoring.
  - Estimated effort: 3–7 days.


2) Security issues
-------------------

- Issue: No authentication/authorization on API endpoints (including `POST /crawl`) and open access to sensitive data.
  - Files: [api/main.py](api/main.py)
  - Severity: P0
  - Impact: Unauthorized users can trigger crawls, enumerate documents/risks, and exfiltrate data. `POST /crawl` can be abused to make the service fetch arbitrary internal URLs (SSRF risk).
  - Recommended fix: Implement strong auth (API keys / OAuth2 / mTLS) and RBAC. Protect admin endpoints (`/crawl`, `/metrics`) behind strong ACLs and network policies. Validate/whitelist `start_url` values or restrict to registry domains when appropriate. Add server-side request validation and outbound URL allowlist for sensitive deployments.
  - Estimated effort: 2–5 days (depends on chosen auth method and rollout plan).

- Issue: Secrets and credentials in `docker-compose.yml` use defaults and services bind ports to host (security exposure).
  - Files: [docker-compose.yml](docker-compose.yml)
  - Severity: P0
  - Impact: Default creds + exposed DB/Qdrant can be attacked on host; secrets may leak.
  - Recommended fix: Remove default credentials; store secrets in a secret manager or environment injection at deploy time; avoid publishing DB port on public interfaces in production; use network isolation.
  - Estimated effort: 0.5–1 day.

- Issue: Uvicorn served without TLS/Ingress placement; no rate limiting; `metrics` endpoint publicly exposed.
  - Files: [Dockerfile.api](Dockerfile.api), [docker-compose.yml](docker-compose.yml)
  - Severity: P1
  - Impact: Traffic interception, abuse of metrics endpoints. Must be guarded by a TLS-terminating reverse proxy and auth.
  - Recommended fix: Run behind an ingress/load-balancer using TLS, add rate-limits, and restrict `/metrics` to internal networks.
  - Estimated effort: 1–3 days.

- Issue: Container runs as root and installs many packages (broad attack surface).
  - Files: [Dockerfile.api](Dockerfile.api), [Dockerfile.crawler](Dockerfile.crawler)
  - Severity: P1
  - Impact: Image compromise can escalate to host-level if host privileges configured incorrectly.
  - Recommended fix: Use a non-root user, minimize installed packages, and run security scanning on images.
  - Estimated effort: 1–2 days.


3) Reliability issues
---------------------

- Issue: DB operations and logging are synchronous and tightly coupled to pipeline; `log_event` commits per call.
  - Files: [crawler/structured_logging.py](crawler/structured_logging.py), [crawler/pipelines.py](crawler/pipelines.py)
  - Severity: P1
  - Impact: High volume of logs can create DB write pressure and coupling; exceptions in logging can affect pipeline stability.
  - Recommended fix: Buffer logs and use async log shipping; avoid committing inside logging helper on critical path. Use a durable log store (ELK/Cloud logging). Record only summary events to DB and batch writes when possible.
  - Estimated effort: 3–7 days.

- Issue: `Document` creation pattern is check-then-insert without robust upsert/IntegrityError handling.
  - Files: [crawler/pipelines.py](crawler/pipelines.py), [database/models.py](database/models.py)
  - Severity: P0
  - Impact: Race conditions under concurrent ingestion can cause duplicate documents or IntegrityError exceptions.
  - Recommended fix: Implement transactional upsert semantics using `INSERT ... ON CONFLICT` or retry-on-IntegrityError flow. Consider SELECT FOR UPDATE when updating current_version. Add a unique index on normalized_url (already present) and handle IntegrityError gracefully.
  - Estimated effort: 1–3 days.

- Issue: Worker job processing logic lacks job leasing/heartbeat and long-running job detection.
  - Files: [worker.py](worker.py)
  - Severity: P1
  - Impact: Workers might claim jobs and hang indefinitely; no mechanism to requeue or reclaim stuck jobs.
  - Recommended fix: Add job lease timestamp + heartbeat while job runs, requeue jobs that exceed lease TTL. Consider distributed locks using Redis.
  - Estimated effort: 2–4 days.


4) Monitoring gaps
-------------------

- Issue: Insufficient health checks for external dependencies (Qdrant, Redis, OCR, Playwright). `/health` only checks DB.
  - Files: [api/main.py](api/main.py), [monitoring.py](monitoring.py)
  - Severity: P0
  - Impact: No automated detection of dependency failures; alerting blind spots.
  - Recommended fix: Extend `/health` to include Qdrant/Redis connectivity checks, verify OCR binaries or model load, and a readiness endpoint checking downstream health. Add liveness/readiness probes for containers in orchestration.
  - Estimated effort: 1–2 days.

- Issue: Metrics coverage missing or incomplete for: vector queue length, Qdrant upsert failures, DB pool usage, disk utilization, per-institution crawl success rates, backlog size, worker heartbeats.
  - Files: [monitoring.py](monitoring.py), [crawler/pipelines.py](crawler/pipelines.py)
  - Severity: P1
  - Impact: Hard to detect throughput issues and failures; SLOs cannot be enforced.
  - Recommended fix: Add metrics for queue lengths, DB connection counts, Qdrant errors, indexing retries, disk usage, and per-institution crawl success/failure rates. Wire alerts (Prometheus + Alertmanager) for SLO breaches.
  - Estimated effort: 3–7 days (instrumentation + dashboards + alert rules).


5) Database bottlenecks
------------------------

- Issue: Default SQLAlchemy engine/pool settings (no explicit `pool_size`, `max_overflow`, timeouts) may not suit production concurrency.
  - Files: [database/session.py](database/session.py)
  - Severity: P1
  - Impact: DB connections exhaustion or high latency under load.
  - Recommended fix: Tune engine kwargs (pool_size, max_overflow, pool_timeout, pool_recycle) to match app concurrency and DB capacity; monitor `pg_stat_activity`.
  - Estimated effort: 1–2 days.

- Issue: Many synchronous DB writes on ingest path (versions, extracted_text, clauses, financial_fields, risk_assessments, logs) and possible hot-row updates (`_mark_prior_versions_not_current`).
  - Files: [crawler/pipelines.py](crawler/pipelines.py)
  - Severity: P1
  - Impact: Lock/contention; long transactions; slow writes can back up the pipeline.
  - Recommended fix: Reduce transaction time, batch inserts where appropriate (bulk insert clauses/financials), move non-critical writes (logs, vector indexing) to background workers, and consider partitioning or archiving old data.
  - Estimated effort: 1–3 weeks depending on changes.


6) Crawler bottlenecks
-----------------------

- Issue: Playwright/Chromium installed in API image and crawler images; heavy runtime and large images.
  - Files: [Dockerfile.api](Dockerfile.api), [Dockerfile.crawler](Dockerfile.crawler), [crawler/scrapy_settings.py](crawler/scrapy_settings.py)
  - Severity: P1
  - Impact: Large images, slow startup, resource contention; unnecessary install in `api` image.
  - Recommended fix: Move Playwright and browser only into crawler images; keep API image slim. Use separate builder images and multi-stage build.
  - Estimated effort: 1–2 days.

- Issue: Pipeline re-downloads PDFs using `download_file` in the pipeline rather than using Scrapy's downloaded response and disk cache.
  - Files: [crawler/pipelines.py](crawler/pipelines.py), [crawler/downloader.py](crawler/downloader.py)
  - Severity: P1
  - Impact: Duplicate downloads and higher network load; missed optimizations of Scrapy download pipeline.
  - Recommended fix: Let Scrapy manage file downloads (FilesPipeline or returning binary payloads) and pass local file paths to pipeline to avoid double fetching.
  - Estimated effort: 2–5 days (refactor spider and pipeline interactions).


7) API bottlenecks
-------------------

- Issue: Endpoints return ORM objects without strict pagination or rate limiting (`/documents`, `/financial_fields`). Heavy queries might cause high memory usage.
  - Files: [api/main.py](api/main.py), [api/crud.py](api/crud.py)
  - Severity: P1
  - Impact: Slow responses, OOM on the API under heavy use.
  - Recommended fix: Implement cursor-based pagination, throttle and per-client rate limiting, and add caching (Redis) for hot reads. Limit response payloads.
  - Estimated effort: 3–7 days.

- Issue: `index_document_version` and `semantic_search` call encoder and Qdrant synchronously and with unbounded timeouts; API search endpoint runs blocking calls with no circuit breaker.
  - Files: [vector/indexer.py](vector/indexer.py), [api/main.py](api/main.py)
  - Severity: P1
  - Impact: API thread starvation when upstream services are slow or down.
  - Recommended fix: Set timeouts and fallback behaviour; add circuit breakers and concurrency limits; perform embedding/indexing asynchronously.
  - Estimated effort: 2–5 days.


8) Deployment risks
-------------------

- Issue: Image size and build time due to Playwright + model dependencies; CI/CD may be slow and brittle.
  - Files: [Dockerfile.api](Dockerfile.api), [Dockerfile.crawler](Dockerfile.crawler), [requirements.txt](requirements.txt)
  - Severity: P1
  - Impact: Slow deploys, risk of build failures, large CVE surface.
  - Recommended fix: Pin dependency versions, split images (API vs crawler), use multi-stage builds, and automated image scanning.
  - Estimated effort: 2–5 days.

- Issue: `api` and `crawler` rely on `init_db()` calling `Base.metadata.create_all` at startup (bypasses Alembic migrations).
  - Files: [api/main.py](api/main.py), [database/session.py](database/session.py), [alembic/versions](alembic/versions)
  - Severity: P1
  - Impact: Schema drift in production and hidden migration failures.
  - Recommended fix: Remove `create_all` from runtime startup; enforce running migrations (alembic upgrade) in deployment pipeline and add migration health checks.
  - Estimated effort: 1–2 days.


9) Missing disaster recovery procedures
---------------------------------------

- Issue: No documented backup/restore procedures for Postgres, no WAL or PITR notes; no snapshots for Qdrant or file volumes.
  - Severity: P0
  - Impact: Potential catastrophic data loss with no tested restore path.
  - Recommended fix: Implement scheduled DB backups (base + WAL / PITR), automated verification of backups, periodic restore drills, Qdrant snapshot + object-store replication, and backup of `storage/raw` and logs (or migrate to S3-like storage). Document runbooks for restore.
  - Estimated effort: 1–3 weeks (including DR drills).


Prioritized action list (short-term)
-----------------------------------
P0 (must fix before production):
- Enforce API authentication/authorization and restrict `POST /crawl` (2–5 days).
- Implement backup and restore runbook for Postgres, Qdrant, and raw storage; start automated backups (3–7 days).
- Decouple embedding and indexing from the ingestion pipeline (design queue + worker) (1–3 weeks).
- Fix upsert/race conditions on `Document` creation and versioning (1–3 days).

P1 (should fix before wide production rollout):
- Add dependency health checks (Qdrant/Redis/OCR) and expand `/health` (1–2 days).
- Tune DB connection pool and instrument slow queries + add monitoring dashboards (1–2 days).
- Improve logging (no synchronous DB commit per event), add centralized logging + rotation (3–7 days).
- Use non-root Docker images and avoid installing Playwright in API image (1–2 days).
- Add rate limiting, pagination, circuit breakers, and request validation (3–7 days).

P2 (future improvements):
- Distributed crawler architecture and scaling strategy, scheduled reindex/backfill, advanced retention and archiving policies, and load testing (2–6 weeks).

Appendix: Quick references (files inspected)
------------------------------------------
- API / endpoints: [api/main.py](api/main.py), [api/crud.py](api/crud.py), [api/schemas.py](api/schemas.py)
- Pipeline and ingest: [crawler/pipelines.py](crawler/pipelines.py)
- Crawler spiders and settings: [crawler/spiders](crawler/spiders), [crawler/scrapy_settings.py](crawler/scrapy_settings.py)
- Downloader, OCR, and fingerprinting: [crawler/downloader.py](crawler/downloader.py), [crawler/ocr.py](crawler/ocr.py), [crawler/fingerprint.py](crawler/fingerprint.py)
- Vector/embedding: [vector/encoder.py](vector/encoder.py), [vector/indexer.py](vector/indexer.py), [vector/qdrant_client.py](vector/qdrant_client.py)
- DB models and session: [database/models.py](database/models.py), [database/session.py](database/session.py), [alembic/versions](alembic/versions)
- Container orchestrator: [Dockerfile.api](Dockerfile.api), [Dockerfile.crawler](Dockerfile.crawler), [docker-compose.yml](docker-compose.yml)

Next steps recommended
----------------------
1. Patch the most urgent P0 items in a dedicated sprint: API auth + DR + pipeline decoupling + upsert safety.
2. Create a staging environment mirroring production (Postgres + Qdrant + Redis) and run a DR restore drill.
3. Add Prometheus alerting and Grafana dashboards for the metrics listed above.
4. Plan a phased rollout: instrument metrics and health checks first, deploy auth and network restrictions, then decouple heavy work and tune DB.

Contact
-------
I can convert this into a prioritized issue board and produce a remediation plan with concrete PRs and acceptance tests—tell me which P0 you want to tackle first.
