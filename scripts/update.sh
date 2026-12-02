#!/usr/bin/env bash
# Update the server to the latest code (run from the repo folder on the server):
#   scripts/update.sh
# Backs up first, remembers the current code + DB schema revision for scripts/rollback.sh, rebuilds,
# applies migrations (the api container runs `alembic upgrade head` on start) and health-checks.
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE="docker compose -f docker-compose.yml -f docker-compose.prod.yml"

mkdir -p .deploy
git rev-parse HEAD > .deploy/previous_commit
$COMPOSE exec -T api alembic current 2>/dev/null | awk '{print $1}' | head -1 > .deploy/previous_db_revision || true
echo "Current version $(git rev-parse --short HEAD), DB revision $(cat .deploy/previous_db_revision 2>/dev/null)."

echo "1/4 Backing up…"
$COMPOSE exec -T backup bash /scripts/backup.sh

echo "2/4 Pulling…"
git pull --ff-only

echo "3/4 Rebuilding and restarting…"
export APP_VERSION="$(git rev-parse --short HEAD)"
# Security patches for Postgres, Redis and Caddy (same major version tags; our own images are rebuilt below).
$COMPOSE pull --ignore-buildable --quiet postgres redis caddy backup || echo "(couldn't pull base images; continuing with the ones we have)"
$COMPOSE up -d --build

echo "4/4 Health check…"
for _ in $(seq 1 30); do
  if $COMPOSE exec -T api python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)" 2>/dev/null; then
    echo "Updated to $APP_VERSION and healthy."
    exit 0
  fi
  sleep 4
done
echo "The app did not become healthy. See: $COMPOSE logs --tail=100 api worker"
echo "To go back: scripts/rollback.sh"
exit 1
