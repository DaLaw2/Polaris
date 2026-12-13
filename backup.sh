#!/bin/bash
# Runs inside polaris-pg: backup.sh <label> <timestamp>
set -euo pipefail
label=$1 ts=$2
dump=/backup/polaris_${label}_${ts}.dump
base=/backup/base/$ts

echo "[..] dump $(basename "$dump")"
pg_dump -U postgres -d polaris -Fc -f "$dump"

echo "[..] base backup base/$ts"
pg_basebackup -U postgres -D "$base" -Ft -Z zstd -X stream -c fast

start=$(grep -o '"Start-LSN": "[^"]*"' "$base/backup_manifest" | cut -d'"' -f4)
first=$(psql -U postgres -Atc "SELECT pg_walfile_name('$start')")
echo "[..] clearing older base backups and the WAL before $first"
find /backup/base -mindepth 1 -maxdepth 1 ! -name "$ts" -exec rm -rf {} +
pg_archivecleanup -x .zst /backup/wal "$first"
find /backup/wal -name '*.backup.zst' ! -name "$first.*" -delete
psql -U postgres -Atqc CHECKPOINT

echo "[ok] $(basename "$dump") and base/$ts; WAL kept from $first"
