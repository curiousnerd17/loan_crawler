#!/usr/bin/env bash
# Restore PostgreSQL from a pg_dump custom-format archive produced by backup.sh.
#
#   ./scripts/restore.sh backups/pg_20260101_023000.dump
#
# WARNING: this DROPS and recreates objects in the target database. Stop the api /
# worker first so nothing writes during the restore.
set -euo pipefail

cd "$(dirname "$0")/.."
set -a; [ -f .env ] && . ./.env; set +a

DUMP_FILE="${1:-}"
if [ -z "$DUMP_FILE" ] || [ ! -f "$DUMP_FILE" ]; then
    echo "usage: $0 <path-to-pg-dump-file>" >&2
    echo "available:" >&2
    ls -1t backups/pg_*.dump 2>/dev/null >&2 || echo "  (none)" >&2
    exit 1
fi

COMPOSE="docker compose -f docker-compose.production.yml"
BASENAME="$(basename "$DUMP_FILE")"

echo "[restore] stopping api + worker to quiesce writes"
$COMPOSE stop api worker || true

echo "[restore] restoring ${BASENAME} into ${POSTGRES_DB} (clean restore)"
# --clean --if-exists drops existing objects before recreating them.
$COMPOSE exec -T db pg_restore -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
    --clean --if-exists --no-owner "/backups/${BASENAME}"

echo "[restore] re-applying any newer migrations"
$COMPOSE run --rm migrate

echo "[restore] restarting api + worker"
$COMPOSE up -d api worker
echo "[restore] done. Verify: curl -fsS http://localhost/health/ready"
