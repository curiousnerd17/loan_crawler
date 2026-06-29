# Security Checklist

## Secrets & configuration
- [ ] Real `.env` is **not** committed (`.gitignore` covers it); only `.env.example` is tracked.
- [ ] `POSTGRES_PASSWORD`, `API_KEY`, `GRAFANA_ADMIN_PASSWORD` are strong and unique
      (`openssl rand`), rotated on a schedule.
- [ ] `DATABASE_URL` password matches `POSTGRES_PASSWORD`.

## Network exposure
- [ ] Only nginx (80/443) and Grafana (3000) publish host ports.
- [ ] `db`, `qdrant`, `redis`, `prometheus`, `api` are reachable only on the internal
      `backend` network (no host port mappings).
- [ ] `/metrics` is blocked at nginx and scraped only internally by Prometheus.

## Application
- [ ] `API_KEY` is set in production → `POST /crawl` requires `X-API-Key`
      (constant-time compare; covered by `tests/test_api_monitoring.py`).
- [ ] nginx rate-limits `/crawl` (5 r/min) and general traffic (30 r/s).
- [ ] Containers run as the non-root `appuser` (see Dockerfiles).
- [ ] SSRF protection in the downloader is active (private-host redirects blocked).

## Transport
- [ ] TLS terminated at nginx (or upstream LB); HTTP redirected to HTTPS in prod.
- [ ] Security headers present (`X-Content-Type-Options`, `X-Frame-Options`,
      `Referrer-Policy`).

## Data
- [ ] Backups encrypted at rest / access-controlled (`backups/` not world-readable).
- [ ] Postgres volume on encrypted storage where required by policy.

## Supply chain
- [ ] Base images pinned to specific tags (postgres:15, qdrant:v1.9.4, nginx:1.27-alpine, …).
- [ ] CI builds images from pinned `requirements.txt`.

## Known residual risks (v1.0)
- Read endpoints are unauthenticated by design (public document data); restrict at
  the network/LB layer if needed.
- Single-node Postgres/Qdrant — no HA in v1.0.
