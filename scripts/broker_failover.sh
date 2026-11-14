#!/usr/bin/env bash
# Этап 5.2: отказ узла-лидера кластера RabbitMQ (некорректное завершение, SIGKILL)
# и переключение quorum-очереди на другой узел.
#   bash scripts/broker_failover.sh
# Вернуть узел: docker compose start <узел>
set -u
Q=notification.appointments
rmq() { docker compose exec -T "$1" sh -c "rabbitmqctl --erlang-cookie \"\$RABBITMQ_COOKIE\" -q $2"; }

echo "1) Кластер: работающие узлы"
rmq rabbitmq1 "cluster_status" | grep -A4 "Running Nodes" | grep rabbit@ | sed 's/^/   /'

echo "2) Очередь $Q: лидер (master) и реплики"
line=$(rmq rabbitmq1 "list_queues name type leader members messages" | grep "^$Q[[:space:]]")
echo "   $line"
leader=$(echo "$line" | awk '{print $3}')
svc=${leader#rabbit@}
if [ -z "$svc" ]; then echo "Не удалось определить лидера"; exit 1; fi

echo "3) Аварийно убиваем узел-лидер $svc (SIGKILL)"
docker compose kill "$svc"

survivor=rabbitmq1; [ "$svc" = "rabbitmq1" ] && survivor=rabbitmq2
echo "4) Ждём выбора нового лидера и переподключения клиентов (~20 с)..."
sleep 20
echo "   Работающие узлы после отказа:"
rmq "$survivor" "cluster_status" | grep -A4 "Running Nodes" | grep rabbit@ | sed 's/^/   /'
echo "   Очередь после отказа:"
echo "   $(rmq "$survivor" "list_queues name type leader members messages" | grep "^$Q[[:space:]]")"
echo "   Переподключение сервисов к живым узлам:"
docker compose logs --no-log-prefix --since 60s appointment-service notification-service 2>/dev/null \
  | python -c "
import sys, json
for line in sys.stdin:
    try:
        d = json.loads(line[line.find('{'):])
    except ValueError:
        continue
    if d.get('logger') == 'mq' or 'broker' in d.get('msg', '') or 'relay' in d.get('msg', ''):
        print('   ', d.get('ts', '')[11:19], d.get('service'), '-', d.get('msg'), d.get('node', ''))
" | tail -n 8

echo
echo "5) Проверьте, что запись и уведомления работают:  python scripts/demo.py"
echo "   Затем верните узел:  docker compose start $svc"
