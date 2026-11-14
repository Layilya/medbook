#!/usr/bin/env bash
# Демонстрация отказа primary PostgreSQL (некорректное завершение master) и failover на standby (ДЗ 5).
#   bash scripts/failover.sh
# После этого вернуть исходную топологию можно только пересоздав primary как реплику
# (иначе будет split-brain — два primary). Для учебного стенда проще: docker compose down -v
set -euo pipefail

echo "1) Состояние репликации на primary:"
docker compose exec -T postgres psql -U postgres -c \
  "SELECT application_name, state, sync_state, replay_lag FROM pg_stat_replication;"

echo "2) Аварийно убиваем primary (SIGKILL — некорректное завершение, как сбой сервера)..."
docker compose kill postgres
start=$(date +%s)

echo "3) Реплика всё ещё read-only:"
docker compose exec -T postgres-replica psql -U postgres -tAc "SELECT pg_is_in_recovery();"

echo "4) Promote реплики до primary..."
docker compose exec -T postgres-replica psql -U postgres -c "SELECT pg_promote();"
sleep 2
echo "   pg_is_in_recovery = $(docker compose exec -T postgres-replica psql -U postgres -tAc 'SELECT pg_is_in_recovery();')"

echo "5) Сервисы сами переключаются: в DATABASE_URL два хоста + target_session_attrs=read-write"
for i in $(seq 1 30); do
  if curl -fsS "http://localhost:${GATEWAY_PORT:-8080}/catalog/doctors" >/dev/null 2>&1; then break; fi
  sleep 1
done
echo "   Восстановлено за ~$(( $(date +%s) - start )) c (это и есть фактический RTO для отказа БД)"
echo "   Проверьте запись:  python scripts/demo.py"
