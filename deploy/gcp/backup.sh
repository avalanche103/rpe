#!/usr/bin/env bash
set -euo pipefail

DB_PATH="${DB_PATH:-/var/lib/rpe/rpe.db}"
BACKUP_DIR="${BACKUP_DIR:-/var/lib/rpe/backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"

mkdir -p "$BACKUP_DIR"
stamp="$(date +%Y%m%d-%H%M%S)"
target="$BACKUP_DIR/rpe-${stamp}.db"
sqlite3 "$DB_PATH" ".backup ${target}"
chmod 644 "$target"

# Keep at least the newest file, delete others older than KEEP_DAYS.
mapfile -t files < <(ls -1t "$BACKUP_DIR"/*.db 2>/dev/null || true)
if ((${#files[@]} > 1)); then
  for path in "${files[@]:1}"; do
    if [[ -n "$(find "$path" -mtime +"$KEEP_DAYS" -print)" ]]; then
      rm -f "$path"
    fi
  done
fi
