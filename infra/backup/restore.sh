#!/bin/sh
# Восстановление БД из резервной копии.
#   sh /scripts/restore.sh                       — список копий
#   sh /scripts/restore.sh <timestamp> <db>      — восстановить одну БД в primary
#   sh /scripts/restore.sh <timestamp> <db> --check — восстановить во временную БД <db>_restore_check (проверка без риска)
set -eu

export PGPASSWORD="$POSTGRES_PASSWORD"
HOST="${RESTORE_HOST:-postgres}"

if [ $# -lt 2 ]; then
  echo "Доступные копии:"; ls -1 /backups | grep -v '^\.' || true
  echo "Использование: restore.sh <timestamp> <db> [--check]"
  exit 1
fi

TS="$1"; DB="$2"; FILE="/backups/$TS/$DB.dump"
[ -f "$FILE" ] || { echo "Нет файла $FILE"; exit 1; }
(cd "/backups/$TS" && grep " $DB.dump\$" SHA256SUMS | sha256sum -c -) || { echo "Контрольная сумма не совпала!"; exit 1; }

if [ "${3:-}" = "--check" ]; then
  TARGET="${DB}_restore_check"
  psql -h "$HOST" -U postgres -d postgres -c "DROP DATABASE IF EXISTS $TARGET" -c "CREATE DATABASE $TARGET"
  pg_restore -h "$HOST" -U postgres -d "$TARGET" --no-owner "$FILE"
  echo "Проверочное восстановление в $TARGET выполнено. Таблицы:"
  psql -h "$HOST" -U postgres -d "$TARGET" -c "\dt+"
  psql -h "$HOST" -U postgres -d postgres -c "DROP DATABASE $TARGET"
else
  echo "Восстанавливаю $DB из $TS в $HOST (существующие объекты будут перезаписаны)..."
  pg_restore -h "$HOST" -U postgres -d "$DB" --clean --if-exists "$FILE"
  echo "Готово."
fi
