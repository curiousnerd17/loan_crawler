# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and the project uses
[Semantic Versioning](https://semver.org/) (see `docs/VERSIONING.md`).

## [1.0.0] — 2026-06-29

First production release. The full document-intelligence pipeline is integrated,
validated, and packaged for deployment.

### Pipeline (feature-complete, frozen)
- Discovery → Downloader → Classification → **OCR Intelligence** → **Clause
  Intelligence** → **Financial Intelligence** → **Risk Intelligence** →
  **Knowledge Graph** → PostgreSQL → FastAPI.
- Knowledge Graph persisted to the additive `knowledge_graphs` table and exposed
  via `GET /documents/{id}/graph`.

### Production / deployment (this release)
- `docker-compose.production.yml` orchestrating api, worker, crawler (on-demand),
  postgres, qdrant, redis, prometheus, grafana, nginx, and a one-shot migrate job.
- `.env.example` for production configuration.
- Liveness (`/health/live`) and readiness (`/health/ready`) probes; existing
  `/health` retained.
- nginx reverse proxy with security headers, gzip, rate limiting, and `/metrics`
  locked to the internal network.
- Prometheus scraping + provisioned Grafana datasource and dashboard.
- Backup (`scripts/backup.sh`) and restore (`scripts/restore.sh`) for PostgreSQL +
  Qdrant; nightly-cron ready.
- GitHub Actions CI: lint, regression tests, migration apply (against Postgres),
  and Docker image builds.
- Operational docs: deployment guide, release / security / monitoring / disaster
  recovery checklists, backup-restore runbook, versioning policy.

### Security
- `POST /crawl` protected by optional `X-API-Key` (configurable via `API_KEY`;
  open in local dev when unset).
- Containers run as a non-root user; internal services are not published to the host.

### Compatibility
- Public API risk levels exposed in the legacy taxonomy (`SAFE`/`CAUTION`/`RISKY`/
  `DANGEROUS`) while the richer intelligence taxonomy is preserved in `details`.
- No breaking changes to existing endpoints. Database changes are additive only.

### Validation
- Full regression suite green (**602 passed, 2 skipped**).
- Adversarial QA pass (multi-page, rotated, scanned, tables, contradictions,
  version history, duplicates, every endpoint): **0 Critical / 0 High** bugs.
- Extraction precision 1.000 across clauses / financials / risks / relationships on
  the representative corpus.

### Known limitations
- Validated against representative fixtures; genuine bank PDFs not bundled.
- Frozen-engine recall gaps: "secured against…" security phrasing; "(floating)"
  not emitted as a separate `FLOATING_RATE` field.
- Semantic vector search requires `sentence-transformers` + Qdrant; degrades to SQL
  search when unavailable.
