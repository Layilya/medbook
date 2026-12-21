#!/bin/sh
# Hot standby реплика PostgreSQL (асинхронная потоковая репликация).
# При первом запуске клонирует primary через pg_basebackup, затем работает в режиме read-only.
# Promote (failover): docker compose exec -u postgres postgres-replica pg_ctl promote
set -eu

if [ "$(id -u)" = "0" ]; then
  mkdir -p "$PGDATA"
  chown postgres:postgres "$PGDATA"
  chmod 700 "$PGDATA"
  exec su-exec postgres /bin/sh "$0" "$@"
fi
PRIMARY_HOST="${PRIMARY_HOST:-postgres}"

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  echo "replica: cloning data from primary ${PRIMARY_HOST}..."
  until PGPASSWORD="$REPLICATION_PASSWORD" pg_basebackup \
      -h "$PRIMARY_HOST" -p 5432 -U replicator \
      -D "$PGDATA" -X stream -R -c fast -P; do
    echo "replica: primary not ready, retry in 3s"
    rm -rf "${PGDATA:?}"/* 2>/dev/null || true
    sleep 3
  done
  # Строка подключения к primary для walreceiver (последняя строка в файле имеет приоритет)
  echo "primary_conninfo = 'host=${PRIMARY_HOST} port=5432 user=replicator password=${REPLICATION_PASSWORD} application_name=replica1'" \
    >> "$PGDATA/postgresql.auto.conf"
  echo "replica: clone finished"
fi

chmod 700 "$PGDATA"
exec postgres -c hot_standby=on
