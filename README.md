# MedBook — запись к врачу (микросервисы)

Учебный сквозной проект курса «Безопасность высоконагруженных систем» (VK × ВШЭ).
Промежуточное решение для коллоквиума: **запускаемое микросервисное приложение с несколькими
сервисами, БД, брокером и кэшем**, плюс сегментация сети, отказоустойчивость и резервное копирование.

Пациент выбирает врача → смотрит свободные слоты → записывается → получает уведомление → может отменить запись.
Администратор ведёт каталог врачей и создаёт расписание.

## Что внутри

| Компонент | Технология | Роль |
|---|---|---|
| **frontend** | nginx + HTML/JS | Веб-интерфейс: врачи, запись, мои записи, уведомления, админка (http://localhost:8080) |
| **gateway** | nginx | Единая точка входа: аутентификация (JWT через `auth_request`), rate limiting, лимиты, request id, балансировка по репликам |
| **auth-service** | FastAPI | Регистрация, вход, выпуск/проверка JWT. БД `auth_db` |
| **catalog-service** ×2 | FastAPI | Специальности, клиники, врачи. Read-heavy, кэш Redis (cache-aside). БД `catalog_db` |
| **appointment-service** ×2 | FastAPI | Расписание и записи. ACID-транзакция записи, идемпотентность, Transactional Outbox → RabbitMQ. БД `appointment_db` |
| **notification-service** | FastAPI | Консьюмер RabbitMQ, уведомления (эмуляция email), дедупликация, DLQ. БД `notification_db` |
| **postgres** + **postgres-replica** | PostgreSQL 16 | Primary + hot standby (потоковая репликация), database-per-service |
| **redis** | Redis 7 | Кэш каталога и свободных слотов |
| **rabbitmq1–3** | RabbitMQ 3.13, кластер | 3 узла, quorum-очереди (лидер + реплики), topic exchange `medbook.events`, DLQ |
| **backup** | pg_dump | Ежедневные резервные копии с проверкой и ротацией |
| prometheus, grafana | (profile `monitoring`) | Метрики, 4 золотых сигнала, алерты |

```mermaid
flowchart LR
    client([Браузер]) -->|HTTP :8080| gw[API Gateway<br/>nginx]
    subgraph internal[Internal zone]
      fe[frontend]
      auth[auth-service]
      cat[catalog-service ×2]
      app[appointment-service ×2]
      notif[notification-service]
    end
    gw -->|/| fe
    gw -->|auth_request| auth
    gw --> cat & app & notif
    app -->|GET /internal/doctors| cat
    subgraph data[Data zone]
      pg[(PostgreSQL primary)] -. репликация .-> pgr[(replica)]
      redis[(Redis)]
      mq[[RabbitMQ ×3<br/>кластер]]
    end
    auth & cat & app & notif --> pg
    cat & app --> redis
    app -->|outbox → события| mq -->|appointment.*| notif
    bk[backup] --> pgr
```

Подробно: [docs/architecture.md](docs/architecture.md) · [docs/security.md](docs/security.md) ·
[docs/reliability.md](docs/reliability.md) · [docs/colloquium.md](docs/colloquium.md)

## Соответствие требованиям промежуточной защиты

| Этап и сценарий | Где реализовано и как показать |
|---|---|
| Зачёт: развёрнутое **веб-приложение**, преподаватель сам видит функции | http://localhost:8080 — сервис `frontend` |
| Зачёт: процедура сборки и деплоя | `docker compose up -d --build`, `docker compose ps` |
| 2.1 Микросервис hello-world | `GET /hello` → `{"message": "Hello, world!"}` (кнопка внизу веб-страницы) |
| 2.2 Отдельные сервисы front, back, отдельные действия | `frontend`, `auth`, `catalog`, `appointment`, `notification` |
| 2.3–2.4 docker-compose, БД, кэш, брокер | `docker-compose.yml` |
| 3.1 INSERT, SELECT, UPDATE, **DELETE** | запись/слоты (INSERT), каталог (SELECT), отмена (UPDATE), удаление слота админом (DELETE) |
| 3.2 SQL-файл схемы БД | `db/*.sql` — сервисы применяют их при старте |
| 3.3–3.4 Кэш и брокер | Redis (cache-aside), RabbitMQ (outbox → публикация, notification → потребление) |
| 4.1 Сегменты сетей | 6 сетей-зон, `docs/security.md` |
| 4.2–4.3 Система контроля связи и **все** правила | Docker-сети (`internal`), `bash scripts/show_rules.sh` |
| 4.4 Разрешённое проходит, запрещённое — нет | `bash scripts/check_network.sh` |
| 4.5 Запрет нужного правила → ошибки | `bash scripts/break_rule.sh` |
| 5.1 Отказ master СУБД (kill) → standby | `bash scripts/failover.sh` |
| 5.2 Отказ узла-лидера брокера → другой узел | `bash scripts/broker_failover.sh` |
| 5.3 Бэкап и восстановление, MTBF/MTTR/SLO | `infra/backup/`, `docs/reliability.md` |

Дополнительно (по семинарам):

| Требование | Где реализовано |
|---|---|
| Коллоквиум: несколько сервисов, БД, брокер, кэш, запускается | `docker-compose.yml` — 4 сервиса + gateway, PostgreSQL, RabbitMQ, Redis |
| ДЗ 1–2: предметная область, C4 (C1/C2), монолит vs микросервисы | `docs/architecture.md` |
| ДЗ 3: сервис ↔ БД, кэш, брокер (запись → БД → инвалидация кэша → событие; чтение cache-aside; consumer) | `appointment-service`, `catalog-service`, `notification-service` |
| ДЗ 3 (семинар): API Gateway, ACID, идемпотентность, saga/компенсация, eventual consistency, наблюдаемость | `gateway/`, `POST /appointments`, отмена, outbox, request id + метрики |
| ДЗ 4: сегментация сети, firewall (явное разрешение / явный запрет) | 6 docker-сетей, `internal: true`; `scripts/check_network.sh`; матрица в `docs/security.md` |
| ДЗ 5: SLA/SLO/SLI, MTBF, MTTR, отказоустойчивость, бэкапы БД | `docs/reliability.md`, реплики сервисов, replica БД + failover, `infra/backup/` |

## Быстрый старт

Нужен Docker Desktop (или Docker Engine + Compose v2) и Python 3 для демо-скрипта.

```bash
cp .env.example .env             # при желании поменяйте пароли
docker compose up -d --build     # первый запуск ~2–4 минуты
docker compose ps                # все сервисы должны быть healthy
python scripts/demo.py           # сценарий демонстрации (17 шагов с проверками)
```

Веб-интерфейс: **http://localhost:8080**. Администратор: `admin@medbook.local` / `Admin12345`
(создаёт расписание и врачей), пациент — регистрируется на странице.

С мониторингом: `docker compose --profile monitoring up -d --build`, затем
Grafana — http://localhost:3000 (admin / `GRAFANA_PASSWORD`), дашборд «MedBook — золотые сигналы»;
Prometheus — http://localhost:19090; RabbitMQ UI — http://localhost:15672 (узлы 2 и 3: :15673, :15674).

Если есть `make`: `make up`, `make demo`, `make netcheck`, `make backup`, `make failover`, `make reset`.

Остановить: `docker compose down` · удалить вместе с данными: `docker compose down -v`.

## API (через gateway, http://localhost:8080)

| Метод и путь | Доступ | Описание |
|---|---|---|
| `POST /auth/register` | все | Регистрация пациента |
| `POST /auth/login` | все | Вход, выдаёт JWT (rate limit 30/мин) |
| `GET /auth/me` | авторизованный | Профиль |
| `GET /catalog/specialties`, `/catalog/clinics` | все | Справочники (кэш) |
| `GET /catalog/doctors?specialty_id=&clinic_id=` | все | Врачи (кэш, заголовок `X-Cache`) |
| `GET /catalog/doctors/{id}` | все | Врач |
| `POST /catalog/doctors`, `PATCH /catalog/doctors/{id}` | admin | Изменение каталога + инвалидация кэша |
| `POST /appointments/slots` | admin | Создать расписание врача на дату |
| `GET /appointments/slots?doctor_id=&date=` | все | Свободные слоты (кэш 30 с) |
| `POST /appointments` + `Idempotency-Key` | patient | Записаться |
| `GET /appointments/me`, `GET /appointments/{id}` | владелец / admin | Мои записи |
| `POST /appointments/{id}/cancel` | владелец / admin | Отмена (компенсация) |
| `GET /notifications/me` | авторизованный | Мои уведомления |
| `DELETE /appointments/slots/{id}` | admin | Удалить свободный слот |
| `GET /hello` | все | Микросервис-заглушка hello-world |

Пример вручную:

```bash
TOKEN=$(curl -s -X POST localhost:8080/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"admin@medbook.local","password":"Admin12345"}' | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
curl -s -i localhost:8080/catalog/doctors | grep -i -E 'x-cache|x-request-id'
```

## Структура

```
docker-compose.yml        # вся система, сети-зоны, healthchecks, реплики
.env.example              # секреты-шаблон (.env не коммитим)
frontend/                 # веб-интерфейс (frontend-микросервис)
gateway/                  # nginx: API Gateway
db/                       # SQL-файлы схем БД
services/Dockerfile       # общий образ (non-root)
services/<name>/app/      # код сервисов
libs/medbook_common/      # логи JSON + request id, метрики, БД, кэш, брокер, авторизация
infra/postgres/           # init (БД и роли), реплика
infra/backup/             # backup.sh / restore.sh
infra/rabbitmq/           # конфигурация кластера RabbitMQ
infra/prometheus, grafana # мониторинг
scripts/                  # demo.py, show_rules.sh, check_network.sh, break_rule.sh, failover.sh, broker_failover.sh
docs/                     # архитектура, безопасность, надёжность, план защиты
```

## Полезные команды для демонстрации

```bash
docker compose logs -f appointment-service notification-service   # JSON-логи с request_id
bash scripts/show_rules.sh                                        # все сетевые правила
bash scripts/check_network.sh                                     # allow / deny между зонами
bash scripts/break_rule.sh                                        # запрет нужного правила -> ошибки
bash scripts/broker_failover.sh                                   # отказ узла-лидера RabbitMQ
docker compose stop redis; curl -i localhost:8080/catalog/doctors  # деградация: работаем без кэша
MSYS_NO_PATHCONV=1 docker compose exec backup sh /scripts/backup.sh --once   # бэкап сейчас (Git Bash)
bash scripts/failover.sh                                           # kill primary БД и promote реплики
```
