# Release Checklist

Use for every production release (see `docs/VERSIONING.md` for version bumps).

## Pre-release
- [ ] `CHANGELOG.md` updated; `VERSION` bumped.
- [ ] Full regression suite green locally: `pytest -q`.
- [ ] Validation harness clean: `python validation/validate.py` (precision ≥ targets).
- [ ] Adversarial QA clean: `python validation/qa_adversarial.py` (0 Critical / 0 High).
- [ ] CI green on the release commit (lint, tests, migrations, docker build).
- [ ] Migrations reviewed; `alembic upgrade head --sql` inspected; chain has a single head.
- [ ] `.env.example` reflects any new configuration; no secrets committed.
- [ ] Docker images build: `docker build -f Dockerfile.api .` and `-f Dockerfile.crawler .`.

## Release
- [ ] Tag the release: `git tag -a v1.0.0 -m "v1.0.0" && git push origin v1.0.0`.
- [ ] Deploy per `docs/DEPLOYMENT.md`; confirm `migrate` exits 0.
- [ ] `GET /health/ready` returns 200; `GET /metrics` scraped by Prometheus.

## Post-release
- [ ] Smoke test: list documents, run one crawl, fetch a graph.
- [ ] Confirm Grafana dashboard shows live data.
- [ ] Verify a backup runs: `./scripts/backup.sh` produces a dump.
- [ ] Announce release; record the deployed tag and image digests.

## Rollback trigger
- [ ] If readiness fails or error rate spikes, roll back to the previous tag and,
      if data is affected, restore from the latest backup (`docs/DISASTER_RECOVERY.md`).
