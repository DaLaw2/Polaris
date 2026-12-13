#!/bin/bash
# Runs in a throwaway container with polaris_pgdata at $PGDATA and the
# backup folder at /backup: restore.sh <stamp> [target time]
set -euo pipefail
stamp=$1 target=${2:-}
base=$(ls -d /backup/base/*/ | tail -1)
base=${base%/}

echo "[..] saving the current data to pre-restore_$stamp.tar.zst"
tar -C "$PGDATA" -cf - . | zstd -q -T0 -o "/backup/pre-restore_$stamp.tar.zst"

echo "[..] unpacking $(basename "$base")"
find "$PGDATA" -mindepth 1 -delete
zstd -dc "$base/base.tar.zst" | tar -x -C "$PGDATA"
tar -xf "$base/pg_wal.tar" -C "$PGDATA/pg_wal"
touch "$PGDATA/recovery.signal"
cp "$PGDATA/postgresql.auto.conf" /tmp/auto.conf
{
    echo "restore_command = 'zstd -dq /backup/wal/%f.zst -o %p'"
    echo "recovery_target_action = 'promote'"
    echo "archive_mode = off"
    [ -n "$target" ] && echo "recovery_target_time = '$target'"
} >> "$PGDATA/postgresql.auto.conf"
chown -R postgres:postgres "$PGDATA"
chmod 700 "$PGDATA"

echo "[..] replaying WAL${target:+ up to $target}"
su postgres -c "pg_ctl -D '$PGDATA' -o '-p 5499 -c shared_buffers=1GB' -w -t 3600 -l /tmp/restore.log start"
until [ "$(su postgres -c "psql -p 5499 -Atc 'SELECT pg_is_in_recovery()'")" = f ]; do sleep 2; done
su postgres -c "psql -p 5499 -d polaris -Atc 'SELECT count(*) FROM works'" | sed 's/^/[ok] works: /'
su postgres -c "pg_ctl -D '$PGDATA' -m fast -w stop"
cp /tmp/auto.conf "$PGDATA/postgresql.auto.conf"
chown postgres:postgres "$PGDATA/postgresql.auto.conf"
grep -E 'redo done|recovery stopping|archive recovery complete' /tmp/restore.log
