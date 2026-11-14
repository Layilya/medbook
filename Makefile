.PHONY: rules break broker-failover env up up-mon down reset ps logs demo netcheck backup backups restore-check failover

env:
	@test -f .env || (cp .env.example .env && echo ".env создан из .env.example")

up: env            ## Запустить всё
	docker compose up -d --build

up-mon: env        ## Запустить вместе с Prometheus + Grafana
	docker compose --profile monitoring up -d --build

down:              ## Остановить
	docker compose --profile monitoring down

reset:             ## Остановить и удалить все данные (тома)
	docker compose --profile monitoring down -v

ps:
	docker compose ps

logs:
	docker compose logs -f --tail=50 gateway appointment-service notification-service

demo:              ## Сценарий демонстрации
	python3 scripts/demo.py

netcheck:          ## Проверка сегментации сети
	bash scripts/check_network.sh

backup:            ## Сделать резервную копию прямо сейчас
	docker compose exec backup sh /scripts/backup.sh --once

backups:           ## Список резервных копий
	docker compose exec backup sh /scripts/restore.sh || true

restore-check:     ## Проверочное восстановление последней копии appointment_db
	docker compose exec backup sh -c 'sh /scripts/restore.sh "$$(ls -1 /backups | grep -v "^\." | sort | tail -n1)" appointment_db --check'

failover:          ## Отказ primary БД и переключение на реплику
	bash scripts/failover.sh

rules:             ## Все сетевые правила
	bash scripts/show_rules.sh

break:             ## Запрет нужного правила -> ошибки
	bash scripts/break_rule.sh

broker-failover:   ## Отказ узла-лидера RabbitMQ
	bash scripts/broker_failover.sh
