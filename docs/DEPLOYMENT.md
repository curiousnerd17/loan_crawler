# Deployment Guide

End-to-end deployment of the Loan Document Intelligence platform with Docker Compose.

## 1. Prerequisites
- Docker Engine 24+ and Docker Compose v2 on the target host.
- A host with ≥ 4 GB RAM (OCR + vector embedding are memory-hungry), ≥ 20 GB disk.
- Outbound network access for the crawler; inbound 80/443 for the API.

## 2. Configure
```bash
git clone <repo> /opt/loan_crawler && cd /opt/loan_crawler
cp .env.example .env
```
Edit `.env` and replace **every** `CHANGE_ME` value:
- `POSTGRES_PASSWORD` and the matching password inside `DATABASE_URL`.
- `API_KEY` (`openssl rand -hex 32`) — required in production.
- `GRAFANA_ADMIN_PASSWORD`.

## 3. Launch
```bash
docker compose -f docker-compose.production.yml up -d --build
```
Boot order is enforced by the compose file:
1. `db` becomes healthy → 2. `migrate` runs `alembic upgrade head` to completion →
3. `api` starts (gated on `migrate` success) → 4. `nginx`, `worker`, monitoring start.

## 4. Verify
```bash
curl -fsS http://localhost/health/live      # {"status":"alive"}
curl -fsS http://localhost/health/ready     # {"status":"ready",...}
curl -fsS http://localhost/documents        # [] on a fresh DB
docker compose -f docker-compose.production.yml ps   # all healthy / migrate Exit 0
```

## 5. First crawl
```bash
curl -X POST http://localhost/crawl -H "X-API-Key: $API_KEY" \
  -H "Content-Type: application/json" -d '{"category":"banks","max_pages":100}'
```

## 6. TLS (recommended)
Terminate TLS at nginx: mount certs into the nginx service, add a `listen 443 ssl;`
server block, and enable the `443:443` port mapping in the compose file. Or place a
managed load balancer / Caddy in front of nginx.

## 7. Upgrades (zero-data-loss)
```bash
git pull
docker compose -f docker-compose.production.yml run --rm migrate   # apply new migrations
docker compose -f docker-compose.production.yml up -d --build api worker nginx
```
Migrations are additive and idempotent; `migrate` is safe to re-run.

## 8. Rollback
```bash
git checkout <previous-tag>
docker compose -f docker-compose.production.yml up -d --build
```
If a migration must be reversed, use `alembic downgrade <revision>` deliberately
(see `docs/DISASTER_RECOVERY.md`) — prefer restoring from backup for data safety.

## Scaling notes
- API throughput: raise `API_WORKERS` and/or run multiple `api` replicas behind nginx.
- Heavy OCR/crawl load: run `worker` replicas; Postgres and Qdrant remain single-node
  in v1.0 (documented limitation).
