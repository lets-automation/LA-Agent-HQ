#!/usr/bin/env bash
# Entry point of the `backup` container: run scripts/backup.sh every night at 02:00 (container TZ, Asia/Kolkata).
set -uo pipefail

echo "backup service started; next run at 02:00 $(date +%Z)"
while true; do
  now=$(date +%s)
  next=$(date -d "today 02:00" +%s)
  if [ "$now" -ge "$next" ]; then
    next=$(date -d "tomorrow 02:00" +%s)
  fi
  sleep $((next - now))
  bash /scripts/backup.sh || echo "backup failed; will retry tomorrow" >&2
done
