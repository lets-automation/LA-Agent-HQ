#!/usr/bin/env bash
# Restore a backup (run on the server from the repo folder).
#   scripts/restore.sh backups/hq-20261012-0200.dump [backups/files-20261012-0200.tar.gz]
# Replaces the current database (and optionally the uploaded files). The app is stopped meanwhile; the current
# database is saved first to backups/hq-before-restore-<time>.dump.
set -euo pipefail
umask 077  # the safety dump holds all company data
cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml"

DUMP="${1:-}"
FILES="${2:-}"
if [ -z "$DUMP" ] || [ ! -f "$DUMP" ]; then
  echo "usage: $0 <backups/hq-YYYYmmdd-HHMM.dump> [backups/files-YYYYmmdd-HHMM.tar.gz]"
  ls -1t backups 2>/dev/null | head -10
  exit 1
fi

read -r -p "This REPLACES the current database with $DUMP. Type 'restore' to continue: " answer
[ "$answer" = "restore" ] || { echo "Cancelled."; exit 1; }

$COMPOSE stop web worker api
# Safety copy of what is there now, so a wrong restore can be undone.
STAMP=$(date +%Y%m%d-%H%M%S)
mkdir -p backups
$COMPOSE exec -T postgres pg_dump -U hq -d hq -Fc > "backups/hq-before-restore-$STAMP.dump"
echo "Saved the current database to backups/hq-before-restore-$STAMP.dump"
# Restore into a fresh, empty database: restoring over the live schema fails when an update added tables after the
# backup was taken (their foreign keys block the drops), which is exactly the rollback case.
$COMPOSE exec -T postgres psql -U hq -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS hq WITH (FORCE);" -c "CREATE DATABASE hq OWNER hq;"
$COMPOSE exec -T postgres pg_restore -U hq -d hq --no-owner --exit-on-error < "$DUMP"
if [ -n "$FILES" ]; then
  $COMPOSE run --rm -T --entrypoint bash backup -c 'cd /data/files && tar -xzf -' < "$FILES"
fi
$COMPOSE up -d
echo "Restored $DUMP${FILES:+ and $FILES}. Check the app, then the health dashboard (Settings → System health)."
