# Backup & Restore Runbook

## What is backed up
- **PostgreSQL** — the system of record (institutions, documents, versions,
  clauses, financial fields, risk assessments, knowledge graphs, crawl logs).
  Backed up as a compressed custom-format `pg_dump`.
- **Qdrant** — vector store (re-derivable by re-indexing, but snapshotted for fast
  recovery). Snapshots live in the `qdrantdata` volume under `/qdrant/snapshots`.

Object/raw PDFs live in the `crawler_storage` volume — back up that volume
separately (e.g. `docker run --rm -v loan-crawler_crawler_storage:/d -v $PWD/backups:/b alpine tar czf /b/storage_$(date +%F).tgz -C /d .`).

## Backup
```bash
./scripts/backup.sh
```
- Writes `backups/pg_<timestamp>.dump` (mounted into the db container at `/backups`).
- Triggers a Qdrant snapshot of all collections.
- Prunes PostgreSQL dumps older than `BACKUP_RETENTION_DAYS` (default 14).

Schedule nightly via cron:
```
30 2 * * *  cd /opt/loan_crawler && ./scripts/backup.sh >> /var/log/loan_backup.log 2>&1
```

## Restore (PostgreSQL)
```bash
./scripts/restore.sh backups/pg_<timestamp>.dump
```
The script stops `api`/`worker`, runs `pg_restore --clean --if-exists`, re-applies any
newer migrations, and restarts the services. Verify with
`curl -fsS http://localhost/health/ready`.

## Restore (Qdrant)
Recover vectors either by restoring the latest snapshot via the Qdrant API, or by
re-indexing from PostgreSQL (the source of truth). Re-indexing is the simplest path
since all text is persisted in `extracted_text`.

## Verification cadence
- [ ] Monthly: restore the latest dump into a throwaway environment and confirm
      `GET /documents` and `GET /documents/{id}/graph` return expected data.
- [ ] Confirm backup files are off-host (replicated to object storage) for DR.
