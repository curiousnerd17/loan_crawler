# Loan Document Intelligence — Production Guide (v1.0.0)

Production operations guide for the integrated document-intelligence platform. For
the system/architecture overview see `README.md`; this document covers **deploying
and running it in production**.

> Architecture is frozen for v1.0. This guide adds no product features — only the
> infrastructure to run the existing system.

## Stack

| Service | Image | Purpose | Host port |
|---|---|---|---|
| nginx | `nginx:1.27-alpine` | Reverse proxy, TLS termination, rate limiting | 80 (443) |
| api | built (`Dockerfile.api`) | FastAPI app | internal :8000 |
| worker | built (`Dockerfile.crawler`) | Crawl-job worker | internal |
| crawler | built (`Dockerfile.crawler`) | On-demand crawl (profile `crawler`) | internal |
| migrate | built (`Dockerfile.api`) | One-shot `alembic upgrade head` | — |
| db | `postgres:15` | Primary datastore | internal :5432 |
| qdrant | `qdrant/qdrant:v1.9.4` | Vector store (semantic search) | internal :6333 |
| redis | `redis:7` | Queue / cache | internal :6379 |
| prometheus | `prom/prometheus` | Metrics scraping | internal :9090 |
| grafana | `grafana/grafana` | Dashboards | 3000 |

Only **nginx** and **grafana** publish host ports. Everything else is reachable
only on the internal `backend` Docker network.

## Quick start

```bash
cp .env.example .env          # then edit every CHANGE_ME secret
docker compose -f docker-compose.production.yml up -d --build
# migrate runs automatically before api starts
curl -fsS http://localhost/health/ready
```

Trigger a crawl (when `API_KEY` is set):

```bash
curl -X POST http://localhost/crawl \
  -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"category":"banks","max_pages":250,"background":true}'
```

Run an on-demand crawl container:

```bash
docker compose -f docker-compose.production.yml --profile crawler run --rm crawler
```

## Configuration

All configuration is via environment variables in `.env` (see `.env.example`).
Key variables: `POSTGRES_*`, `DATABASE_URL`, `QDRANT_*`, `REDIS_URL`, `API_KEY`,
`API_WORKERS`, `LOG_LEVEL`, `GRAFANA_ADMIN_PASSWORD`, `BACKUP_RETENTION_DAYS`.

## Health & probes

| Endpoint | Meaning | Use |
|---|---|---|
| `GET /health/live` | process is up (no deps) | liveness / restart decisions |
| `GET /health/ready` | DB reachable (qdrant best-effort) → `200`, else `503` | readiness / load-balancer gating |
| `GET /health` | legacy combined check | backward compatibility |
| `GET /metrics` | Prometheus metrics (internal only) | scraping |

## Operations

- **Migrations:** `docker compose -f docker-compose.production.yml run --rm migrate` (or `./scripts/migrate.sh`).
- **Backup:** `./scripts/backup.sh` (cron-friendly; PostgreSQL dump + Qdrant snapshot).
- **Restore:** `./scripts/restore.sh backups/pg_<stamp>.dump`.
- **Logs:** `docker compose -f docker-compose.production.yml logs -f api` (JSON file driver, rotated 10 MB × 5).
- **Dashboards:** Grafana at `http://<host>:3000` (login from `.env`).

See `docs/DEPLOYMENT.md`, `docs/BACKUP_RESTORE.md`, `docs/DISASTER_RECOVERY.md`,
`docs/MONITORING_CHECKLIST.md`, `docs/SECURITY_CHECKLIST.md`, and
`docs/RELEASE_CHECKLIST.md` for full runbooks.

## Versioning

Semantic Versioning; current release **v1.0.0** (see `CHANGELOG.md` and
`docs/VERSIONING.md`).
