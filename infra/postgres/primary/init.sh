#!/bin/bash
# Выполняется один раз при первом запуске primary (пустой том).
# Database-per-service: у каждого сервиса своя БД и свой пользователь; чужие БД ему недоступны.
set -eo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<EOSQL
-- Пользователь для потоковой репликации (hot standby)
CREATE ROLE medbook_monitor WITH LOGIN PASSWORD '${MONITOR_DB_PASSWORD}';
GRANT pg_monitor TO medbook_monitor;
CREATE ROLE replicator WITH REPLICATION LOGIN PASSWORD '${REPLICATION_PASSWORD}';

-- Пользователь для резервного копирования: только чтение
CREATE ROLE backup_user WITH LOGIN PASSWORD '${BACKUP_DB_PASSWORD}';
GRANT pg_read_all_data TO backup_user;

CREATE ROLE auth_user         WITH LOGIN PASSWORD '${AUTH_DB_PASSWORD}';
CREATE ROLE catalog_user      WITH LOGIN PASSWORD '${CATALOG_DB_PASSWORD}';
CREATE ROLE appointment_user  WITH LOGIN PASSWORD '${APPOINTMENT_DB_PASSWORD}';
CREATE ROLE notification_user WITH LOGIN PASSWORD '${NOTIFICATION_DB_PASSWORD}';

CREATE DATABASE auth_db         OWNER auth_user;
CREATE DATABASE catalog_db      OWNER catalog_user;
CREATE DATABASE appointment_db  OWNER appointment_user;
CREATE DATABASE notification_db OWNER notification_user;

-- По умолчанию PUBLIC может подключаться к любой БД — запрещаем
REVOKE ALL ON DATABASE auth_db, catalog_db, appointment_db, notification_db FROM PUBLIC;
GRANT CONNECT ON DATABASE auth_db         TO auth_user, backup_user;
GRANT CONNECT ON DATABASE catalog_db      TO catalog_user, backup_user;
GRANT CONNECT ON DATABASE appointment_db  TO appointment_user, backup_user;
GRANT CONNECT ON DATABASE notification_db TO notification_user, backup_user;
EOSQL

# Разрешаем реплике подключаться по протоколу репликации
echo "host replication replicator all scram-sha-256" >> "$PGDATA/pg_hba.conf"

echo "medbook: databases, roles and replication user created"
