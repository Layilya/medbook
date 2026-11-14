# Безопасная архитектура MedBook

## 1. Границы доверия (сетевые зоны)

| Зона | Docker-сеть | Кто внутри | Доступ снаружи |
|---|---|---|---|
| Public | `edge_net` | gateway | порт 8080 |
| Internal | `app_net` (`internal: true`) | gateway, frontend, сервисы, prometheus | нет |
| Data: БД | `db_net` (`internal: true`) | postgres, replica, backup, 4 сервиса | нет |
| Data: кэш | `cache_net` (`internal: true`) | redis, catalog, appointment | нет |
| Data: брокер | `mq_net` (`internal: true`) | rabbitmq1–3 (кластер), appointment, notification | нет |
| Admin | `ops_net` | веб-интерфейсы RabbitMQ, Prometheus, Grafana | только `127.0.0.1` |

Контейнеры видят друг друга **только при наличии общей сети** — это работает как firewall с политикой
«по умолчанию запрещено». Сети с `internal: true` не имеют выхода в интернет: скомпрометированный сервис
не может выгрузить данные наружу или скачать вредоносный код.

```mermaid
flowchart LR
  inet((Интернет)) -->|TCP 8080| gw
  subgraph edge_net
    gw[gateway]
  end
  subgraph app_net
    gw2[gateway] --- auth & cat[catalog] & app[appointment] & notif[notification]
  end
  subgraph db_net
    pg[(postgres)] --- pgr[(replica)] --- bk[backup]
  end
  subgraph cache_net
    redis[(redis)]
  end
  subgraph mq_net
    mq[[rabbitmq1–3]]
  end
  auth --> pg
  cat --> pg
  cat --> redis
  app --> pg
  app --> redis
  app --> mq
  notif --> pg
  notif --> mq
```

## 2. Правила межсетевого экрана (матрица разрешённых потоков)

Формат как на семинаре 4. Всё, что не перечислено, — запрещено.

| Источник | Направление | Протокол | Назначение | Порт | Зачем |
|---|---|---|---|---|---|
| internet | IN | TCP | gateway | 8080 | публичный API |
| gateway | OUT | TCP | auth-service | 8000 | проверка JWT, /auth/* |
| gateway | OUT | TCP | catalog-service | 8000 | /catalog/* |
| gateway | OUT | TCP | appointment-service | 8000 | /appointments* |
| gateway | OUT | TCP | notification-service | 8000 | /notifications/* |
| appointment-service | OUT | TCP | catalog-service | 8000 | данные врача при создании расписания |
| auth/catalog/appointment/notification | OUT | TCP | postgres, postgres-replica | 5432 | своя БД |
| catalog, appointment | OUT | TCP | redis | 6379 | кэш |
| appointment, notification | OUT | TCP | rabbitmq1, rabbitmq2, rabbitmq3 | 5672 | события |
| rabbitmq1–3 | OUT/IN | TCP | друг друга | 4369, 25672 | кластер (Erlang distribution) |
| gateway | OUT | TCP | frontend | 80 | веб-интерфейс |
| postgres-replica | OUT | TCP | postgres | 5432 | репликация |
| backup | OUT | TCP | postgres-replica, postgres | 5432 | pg_dump |
| prometheus | OUT | TCP | сервисы | 8000 | /metrics |
| localhost | IN | TCP | rabbitmq1–3 / prometheus / grafana | 15672–15674 / 19090 / 3000 | администрирование |

**Как показать:** все правила — `bash scripts/show_rules.sh`; разрешённое проходит, запрещённое нет —
`bash scripts/check_network.sh`; запрет нужного правила приводит к ошибкам — `bash scripts/break_rule.sh`.

**Явные запреты, проверяемые скриптом `scripts/check_network.sh`:**

| Источник | Назначение | Почему запрещено |
|---|---|---|
| auth-service | redis, rabbitmq | сервису аутентификации не нужны кэш и брокер — меньше поверхность атаки |
| catalog-service | rabbitmq | не публикует события |
| notification-service | redis | не использует кэш |
| gateway | postgres | публичная зона не должна видеть данные |
| любой контейнер из зоны без общей сети | IP-адрес redis/rabbitmq | запрет по сети, а не только по DNS-имени |

## 3. Меры защиты в проекте

**Аутентификация и авторизация**
* JWT (HS256, срок жизни 60 мин, `iss`, обязательные `exp`/`sub`), алгоритм зафиксирован при проверке
  (защита от `alg=none` и подмены алгоритма).
* Проверка токена — на gateway (`auth_request`). Gateway **затирает** клиентские `X-User-*`
  заголовки — подделать пользователя нельзя (проверяется в `demo.py`, шаг 6).
* Авторизация в сервисах: роли (`admin` / `patient`) + контекстная проверка владельца.
  Чужая запись → `404`, а не `403`: не раскрываем факт существования (защита от IDOR).
* Пароли: PBKDF2-HMAC-SHA256, 210 000 итераций, уникальная соль; сравнение за постоянное время;
  для несуществующего email тоже считается хэш (нельзя перебором узнать зарегистрированные адреса).

**Защита от злоупотреблений**
* Rate limiting: 20 запросов/с на IP для API, 30 в минуту на `/auth/login|register` (перебор паролей),
  не более 50 соединений с IP.
* Лимит тела запроса 64 КБ, таймауты чтения заголовков/тела; валидация входных данных (Pydantic).
* Параметризованные SQL-запросы (asyncpg `$1`) — защита от SQL-инъекций.

**Принцип наименьших привилегий**
* Database-per-service: отдельный пользователь PostgreSQL на сервис, `CONNECT` к чужим БД отозван;
  backup — только чтение (`pg_read_all_data`); отдельный пользователь для репликации.
* Контейнеры сервисов: non-root (uid 10001), `read_only` файловая система, `cap_drop: ALL`,
  `no-new-privileges`, лимиты CPU/памяти (защита соседей от исчерпания ресурсов).
* Redis с паролем, RabbitMQ не с гостевой учёткой; админ-интерфейсы только на `127.0.0.1`.
* Внутренние эндпоинты (`/internal/*`, `/metrics`, `/docs`) не публикуются через gateway.

**Секреты** — в `.env` (не коммитится), в репозитории только `.env.example`.

**Аудит** — JSON-логи с `request_id` и `user_id` на gateway и в сервисах; неуспешные входы логируются.

## 4. План до итоговой защиты (темы 7–10)

* TLS на gateway (HTTPS), HSTS; mTLS между сервисами.
* WAF (ModSecurity / OWASP CRS) перед gateway, Anti-DDoS.
* Refresh-токены и отзыв токенов (denylist в Redis), блокировка после N неудачных входов.
* Хранилище секретов (Vault / Docker secrets) вместо `.env`; шифрование резервных копий.
* Отдельные учётные записи RabbitMQ на сервис с правами только на свои exchange/queue.
* Централизованный сбор логов и аудит действий администратора.
