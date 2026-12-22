#!/usr/bin/env bash
# Dump the HomeCloud PostgreSQL database (the catalogue) to a compressed file.
# Run on the server:  deploy/scripts/backup-db.sh [target-dir]   (default ~/homecloud-backups)
# Keeps the newest 14 dumps. Schedule with cron/systemd timer; Restic covers off-box copies (Phase 8).
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
dest="${1:-$HOME/homecloud-backups}"
umask 077
mkdir -p "$dest"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
out="$dest/homecloud-db-$stamp.sql.gz"
docker compose -f "$root/deploy/compose.yaml" --env-file "$root/deploy/.env" exec -T postgres \
  pg_dump -U homecloud -d homecloud --no-owner | gzip -9 > "$out.partial"
mv "$out.partial" "$out"
echo "wrote $out ($(du -h "$out" | cut -f1))"
find "$dest" -maxdepth 1 -name 'homecloud-db-*.sql.gz' -print0 | sort -z | head -z -n -14 | xargs -0 -r rm -f
