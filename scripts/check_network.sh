#!/usr/bin/env bash
# Проверка сегментации сети (ДЗ 4): явно разрешённые и явно запрещённые потоки.
# Запуск из корня проекта после `docker compose up -d`:  bash scripts/check_network.sh
set -u

PROBE='import socket,sys
h,p=sys.argv[1],int(sys.argv[2])
try:
    socket.create_connection((h,p),timeout=2).close(); print("OPEN")
except OSError as e:
    print("BLOCKED:"+type(e).__name__)'

pass=0; fail=0
probe() {  # probe <from> <host> <port> <expect: OPEN|BLOCKED>
  local from="$1" host="$2" port="$3" expect="$4" out
  out="$(docker compose exec -T "$from" python -c "$PROBE" "$host" "$port" 2>/dev/null | tr -d '\r')"
  if [[ "$out" == "$expect"* ]]; then
    printf "  \033[32m✔\033[0m %-22s -> %-22s %-6s %s\n" "$from" "$host" "$port" "$out"; pass=$((pass+1))
  else
    printf "  \033[31m✘\033[0m %-22s -> %-22s %-6s %s (ожидалось %s)\n" "$from" "$host" "$port" "${out:-нет ответа}" "$expect"; fail=$((fail+1))
  fi
}
ip_of() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$(docker compose ps -q "$1" | head -n1)" | awk '{print $1}'; }

echo "Разрешено (allow):"
probe appointment-service  postgres             5432 OPEN
probe appointment-service  redis                6379 OPEN
probe appointment-service  rabbitmq1            5672 OPEN
probe appointment-service  catalog-service      8000 OPEN
probe catalog-service      redis                6379 OPEN
probe notification-service rabbitmq1            5672 OPEN
probe auth-service         postgres             5432 OPEN

echo "Запрещено (deny) — нет общей сети, имя не резолвится:"
probe auth-service         redis                6379 BLOCKED
probe auth-service         rabbitmq1            5672 BLOCKED
probe catalog-service      rabbitmq1            5672 BLOCKED
probe notification-service redis                6379 BLOCKED

echo "Запрещено (deny) — даже по IP-адресу пакеты не доходят:"
probe auth-service         "$(ip_of redis)"     6379 BLOCKED
probe catalog-service      "$(ip_of rabbitmq1)" 5672 BLOCKED

echo "Gateway (зона Public) не видит зону Data:"
if docker compose exec -T gateway sh -c "nc -z -w 2 postgres 5432" >/dev/null 2>&1; then
  printf "  \033[31m✘\033[0m gateway -> postgres:5432 OPEN (ожидалось BLOCKED)\n"; fail=$((fail+1))
else
  printf "  \033[32m✔\033[0m gateway -> postgres:5432 BLOCKED\n"; pass=$((pass+1))
fi

echo "Снаружи доступен только gateway:"
docker compose ps --format '  {{.Service}}: {{.Ports}}' | grep -E '0\.0\.0\.0|127\.0\.0\.1|\[::\]' || true

echo; echo "Итого: OK=$pass, FAIL=$fail"
[ "$fail" -eq 0 ]
