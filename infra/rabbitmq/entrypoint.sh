#!/bin/sh
# Общий секрет (Erlang cookie) для узлов кластера: без одинакового cookie узлы
# не могут объединиться. Записываем его из переменной окружения и запускаем
# стандартный entrypoint образа RabbitMQ.
set -e
printf '%s' "$RABBITMQ_COOKIE" > /var/lib/rabbitmq/.erlang.cookie
chown rabbitmq:rabbitmq /var/lib/rabbitmq/.erlang.cookie
chmod 600 /var/lib/rabbitmq/.erlang.cookie
exec docker-entrypoint.sh rabbitmq-server
