#!/usr/bin/env bash
# Production backup: PostgreSQL logical dump + Qdrant snapshot.
#
# Run on the Docker host:
#   ./scripts/backup.sh
# Schedule via cron, e.g. nightly at 02:30:
#   30 2 * * *  /opt/loan_crawler/scripts/backup.sh >> /var/log/loan_backup.log 2>&1
#
# Backups are written to ./backups (mounted into the db container at /backups).
set -euo pipefail

cd "$(dirname "$0")/.."
set -a; [ -f .env ] && . ./.env; set +a

COMPOSE="docker compose -f docker-compose.production.yml"
STAMP="$(date +%Y%m%d_%H%M%S)"
BACKUP_DIR="backups"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
mkdir -p "$BACKUP_DIR"

echo "[backup] PostgreSQL dump -> $BACKUP_DIR/pg_${STAMP}.dump"
# Custom-format dump (compressed, restorable with pg_restore).
$COMPOSE exec -T db pg_dump -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -F c \
    -f "/backups/pg_${STAMP}.dump"

echo "[backup] Qdrant snapshot"
# Trigger a full snapshot of every collection via the Qdrant API.
$COMPOSE exec -T qdrant sh -c \
    'wget -q -O- --post-data="" http://localhost:6333/snapshots >/dev/null 2>&1 || true'
# Persisted snapshots live in the qdrantdata volume under /qdrant/snapshots.

echo "[backup] pruning dumps older than ${RETENTION_DAYS} days"
find "$BACKUP_DIR" -name 'pg_*.dump' -type f -mtime "+${RETENTION_DAYS}" -delete || true

echo "[backup] done. Latest: $(ls -1t "$BACKUP_DIR"/pg_*.dump 2>/dev/null | head -1)"
