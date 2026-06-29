#!/usr/bin/env bash
# Apply database migrations to head. Safe to run repeatedly (idempotent).
# Usage:
#   ./scripts/migrate.sh                       # against $DATABASE_URL
#   docker compose -f docker-compose.production.yml run --rm migrate
set -euo pipefail

cd "$(dirname "$0")/.."

echo "[migrate] current revision:"
python -m alembic current || true

echo "[migrate] upgrading to head..."
python -m alembic upgrade head

echo "[migrate] now at:"
python -m alembic current
echo "[migrate] done."
