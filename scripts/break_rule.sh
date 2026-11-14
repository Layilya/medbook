#!/usr/bin/env bash
# Этап 4.5: запрещаем НУЖНОЕ легитимное правило «appointment-service → PostgreSQL»
# и показываем, что система выдаёт ошибки; затем возвращаем правило.
#   bash scripts/break_rule.sh
set -u
NET=medbook_db_net
URL="http://localhost:${GATEWAY_PORT:-8080}/appointments/slots?doctor_id=1"
PROBE='import socket,sys
try:
    socket.create_connection((sys.argv[1],int(sys.argv[2])),timeout=2).close(); print("OPEN")
except OSError as e:
    print("BLOCKED:"+type(e).__name__)'
IDS=$(docker compose ps -q appointment-service)
# каждый запрос — на новую дату, чтобы ответ точно шёл из БД, а не из кэша
api() { curl -s -m 20 -w "  -> HTTP %{http_code}\n" "$URL&date=2030-0$((RANDOM % 9 + 1))-1$((RANDOM % 9))"; echo; }

echo "1) Правило разрешено: appointment-service -> postgres:5432"
printf "   сеть: "; docker compose exec -T appointment-service python -c "$PROBE" postgres 5432
printf "   API (чтение слотов из БД): "; api

echo "2) ЗАПРЕЩАЕМ правило: отключаем appointment-service (все реплики) от сети $NET"
for id in $IDS; do docker network disconnect "$NET" "$id"; done
printf "   сеть: "; docker compose exec -T appointment-service python -c "$PROBE" postgres 5432
printf "   API (ожидается ошибка): "; api

echo "3) Возвращаем правило"
for id in $IDS; do docker network connect "$NET" "$id"; done
sleep 3
printf "   сеть: "; docker compose exec -T appointment-service python -c "$PROBE" postgres 5432
printf "   API: "; api
