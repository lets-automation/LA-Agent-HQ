#!/usr/bin/env bash
# Restore a backup (run on the server from the repo folder).
#   scripts/restore.sh backups/hq-20261012-0200.dump [backups/files-20261012-0200.tar.gz]
# Replaces the current database (and optionally the uploaded files). The app is stopped meanwhile.
set -euo pipefail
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
$COMPOSE exec -T postgres pg_restore -U hq -d hq --clean --if-exists --no-owner < "$DUMP"
if [ -n "$FILES" ]; then
  $COMPOSE run --rm -T --entrypoint bash backup -c 'cd /data/files && tar -xzf -' < "$FILES"
fi
$COMPOSE up -d
echo "Restored $DUMP${FILES:+ and $FILES}. Check the app, then the health dashboard (Settings → System health)."
