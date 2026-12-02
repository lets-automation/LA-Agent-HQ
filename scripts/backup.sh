#!/usr/bin/env bash
# One backup run (inside the `backup` container): Postgres dump + uploaded files, keep BACKUP_KEEP_DAYS days.
# Also writes /data/files/.backup-status.json for the health dashboard.
# Manual run:  docker compose -f docker-compose.yml -f docker-compose.prod.yml exec backup bash /scripts/backup.sh
set -uo pipefail
umask 077  # dumps hold all company data: owner-only on the host

KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"
DIR=/backups
STAMP="$(date +%Y%m%d-%H%M)"
DUMP="hq-$STAMP.dump"
FILES="files-$STAMP.tar.gz"
mkdir -p "$DIR"

status() {  # ok file error
  printf '{"ok": %s, "finished_at": "%s", "file": "%s", "error": "%s"}\n' \
    "$1" "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" "$2" "$3" > /data/files/.backup-status.json
}

if ! pg_dump -h postgres -U hq -d hq -Fc -f "$DIR/$DUMP.partial"; then
  rm -f "$DIR/$DUMP.partial"
  status false "" "pg_dump failed"
  echo "backup FAILED: pg_dump" >&2
  exit 1
fi
mv "$DIR/$DUMP.partial" "$DIR/$DUMP"

# Uploaded files, knowledge docs and deliverables (the embedding model cache is re-downloadable).
if ! tar -czf "$DIR/$FILES" --exclude=./models --exclude=./.backup-status.json -C /data/files .; then
  status false "$DUMP" "files archive failed"
  echo "backup FAILED: files archive" >&2
  exit 1
fi

find "$DIR" -maxdepth 1 -name 'hq-*.dump' -mtime +"$KEEP_DAYS" -delete
find "$DIR" -maxdepth 1 -name 'files-*.tar.gz' -mtime +"$KEEP_DAYS" -delete
status true "$DUMP" ""
echo "backup ok: $DUMP, $FILES ($(du -h "$DIR/$DUMP" | cut -f1) database)"
