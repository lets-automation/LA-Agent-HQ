#!/usr/bin/env bash
# Undo the last scripts/update.sh: put the database schema back, then the previous code.
#   scripts/rollback.sh
# If the downgrade can't run (or data must be rewound too), restore the backup taken by update.sh:
#   scripts/restore.sh backups/<newest hq-*.dump>
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml"

[ -f .deploy/previous_commit ] || { echo "No previous version recorded (.deploy/previous_commit). Nothing to roll back."; exit 1; }
PREV_COMMIT="$(cat .deploy/previous_commit)"
PREV_REV="$(cat .deploy/previous_db_revision 2>/dev/null || true)"

if [ -n "$PREV_REV" ]; then
  echo "1/2 Downgrading the database schema to $PREV_REV (with the NEW code, which knows how)…"
  $COMPOSE exec -T api alembic downgrade "$PREV_REV"
fi

echo "2/2 Switching code back to $PREV_COMMIT and rebuilding…"
git checkout --detach "$PREV_COMMIT"
APP_VERSION="$(git rev-parse --short HEAD)" $COMPOSE up -d --build
echo "Rolled back to $(git rev-parse --short HEAD). When the problem is fixed: git checkout main && scripts/update.sh"
