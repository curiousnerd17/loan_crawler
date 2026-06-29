# Disaster Recovery Checklist

Objectives (v1.0 single-node targets):
- **RPO** (max data loss): ≤ 24h (nightly backups) — tighten with more frequent
  `backup.sh` runs / WAL archiving.
- **RTO** (max downtime): ≤ 1h to redeploy from images + restore latest dump.

## Scenario: host lost / full rebuild
1. Provision a new host with Docker; clone the repo at the released tag.
2. Restore `.env` from your secret store.
3. `docker compose -f docker-compose.production.yml up -d db` and wait until healthy.
4. Copy the latest `backups/pg_*.dump` to the host and run
   `./scripts/restore.sh backups/pg_<stamp>.dump`.
5. `docker compose -f docker-compose.production.yml up -d --build` (brings up the rest).
6. Re-index Qdrant from Postgres (or restore the Qdrant snapshot).
7. Verify: `GET /health/ready` == 200, `GET /documents` returns data, dashboards live.

## Scenario: database corruption
1. `docker compose ... stop api worker`.
2. Restore the last known-good dump (`./scripts/restore.sh ...`).
3. Re-apply migrations (the restore script does this) and restart.

## Scenario: bad migration
1. Stop writers (`stop api worker`).
2. Restore from the pre-deploy backup (preferred — no data loss risk), **or**
   `python -m alembic downgrade <previous_revision>` if the migration is cleanly reversible.
3. Redeploy the previous release tag.

## Scenario: Qdrant lost
- Non-fatal: `GET /health/ready` stays 200, `/search` degrades to SQL search.
- Recover by restoring the snapshot or re-indexing from `extracted_text`.

## Scenario: API unhealthy
- Check `docker compose logs api` and `GET /health/ready` (which dependency failed).
- `migrate` not completed → DB unreachable: fix DB, re-run `migrate`, restart api.

## Drills
- [ ] Quarterly full DR rehearsal in a staging environment.
- [ ] Confirm backups are stored off-host and are restorable.
