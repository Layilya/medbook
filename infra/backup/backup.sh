#!/bin/sh
# Резервное копирование БД всех сервисов (логический бэкап pg_dump, custom format).
#  * снимаем с реплики, чтобы не нагружать primary (если реплика недоступна — с primary);
#  * проверяем каждую копию (pg_restore --list) и считаем контрольную сумму;
#  * пишем во временную папку <ts>.partial и переименовываем только после успеха:
#    недоделанная копия (сбой посреди бэкапа) никогда не выглядит как готовая;
#  * храним последние BACKUP_KEEP копий (ротация).
# Запуск разово: sh /scripts/backup.sh --once
set -eu

INTERVAL="${BACKUP_INTERVAL_SECONDS:-86400}"
KEEP="${BACKUP_KEEP:-7}"
DBS="auth_db catalog_db appointment_db notification_db"
BACKUP_HOST="${BACKUP_HOST:-postgres-replica}"
FALLBACK_HOST="${BACKUP_FALLBACK_HOST:-postgres}"
export PGPASSWORD="$BACKUP_DB_PASSWORD"

log() { echo "{\"ts\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"service\":\"backup\",\"msg\":\"$*\"}"; }

run_backup() {
  host="$BACKUP_HOST"
  if ! pg_isready -h "$host" -p 5432 -q; then
    log "host $host unavailable, using $FALLBACK_HOST"
    host="$FALLBACK_HOST"
  fi
  # Lock across manual and scheduled backup processes. Never delete another process's partial.
  if ! mkdir /backups/.backup-lock 2>/dev/null; then
    log "backup already running (or stale lock)"
    return 1
  fi
  trap 'rmdir /backups/.backup-lock 2>/dev/null || true' EXIT
  while [ -e "/backups/$(date -u +%Y%m%dT%H%M%SZ)" ]; do sleep 1; done
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  dir="/backups/$ts.partial"
  mkdir "$dir"
  for db in $DBS; do
    pg_dump -h "$host" -U backup_user -d "$db" -Fc -Z 6 -f "$dir/$db.dump"
    pg_restore --list "$dir/$db.dump" > /dev/null   # проверка, что копия читается
    (cd "$dir" && sha256sum "$db.dump" >> SHA256SUMS)
  done
  echo "source=$host created_at=$ts dbs=\"$DBS\"" > "$dir/MANIFEST"
  mv "$dir" "/backups/$ts"             # копия готова только после всех проверок
  printf "medbook_backup_last_success_timestamp_seconds %s\n" "$(date +%s)" > /metrics/.backup.prom.tmp
  mv /metrics/.backup.prom.tmp /metrics/backup.prom
  log "backup $ts done from $host ($(du -sh "/backups/$ts" | cut -f1))"

  # Ротация: оставляем KEEP последних
  count="$(ls -1d /backups/*Z/ 2>/dev/null | wc -l)"
  if [ "$count" -gt "$KEEP" ]; then
    ls -1d /backups/*Z/ | sort | head -n "$((count - KEEP))" | while read -r old; do
      rm -rf "$old"
      log "rotated $old"
    done
  fi
}

if [ "${1:-}" = "--once" ]; then
  run_backup
  exit 0
fi

log "scheduler started: every ${INTERVAL}s, keep ${KEEP}"
while true; do
  # отдельный процесс, чтобы set -e внутри сработал и сбой не прошёл молча
  sh "$0" --once || log "backup FAILED"
  sleep "$INTERVAL"
done
