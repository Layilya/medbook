# Архитектура MedBook

## 1. Предметная область

Сервис онлайн-записи к врачу для сети клиник.

**Пользовательские сценарии (user journeys)**

| Сценарий | Кто | Вход → результат | Успех |
|---|---|---|---|
| Найти врача | любой | специальность/клиника → список врачей | ответ < 300 мс |
| Посмотреть свободное время | любой | врач + дата → свободные слоты | ответ < 300 мс, отставание ≤ 30 с |
| Записаться | пациент | слот → запись | запись создана ровно один раз |
| Получить подтверждение | пациент | — → уведомление | доставлено ≤ 1 мин |
| Отменить запись | пациент | запись → отмена | слот снова свободен |
| Вести каталог и расписание | администратор | врач, интервал → слоты | — |

**Инварианты** (должны выполняться при сбоях и параллельных запросах):

1. На один слот — не более одной активной записи (иначе два пациента придут к врачу в одно время).
2. Повтор запроса на запись (двойной клик, ретрай после таймаута) не создаёт вторую запись.
3. Пациент видит и отменяет только свои записи.
4. Уведомление о записи не теряется и не дублируется.

## 2. Почему микросервисы, а не монолит

| Часть | Профиль нагрузки | Риск | Темп изменений | Вывод |
|---|---|---|---|---|
| Каталог врачей | read-heavy, допустимо отставание | низкий | средний (UI, поиск) | отдельный сервис + кэш, горизонтально масштабируется |
| Расписание и записи | write-critical | высокий (инвариант 1) | низкий | отдельный владелец инварианта, ACID внутри |
| Уведомления | фоновая | низкий, не должен блокировать запись | высокий (каналы: email, SMS, push) | асинхронно через брокер |
| Аутентификация | на каждый запрос | высокий (безопасность) | низкий | отдельный сервис, изолирован от кэша и брокера |

Разные SLO, профили нагрузки и риски — аргумент за разделение (семинар 3). Расписание (слоты) и записи
**не** разделены на два сервиса: у них общий инвариант и высокая связность — граница была бы слишком мелкой,
а запись потребовала бы распределённой транзакции.

## 3. C4 — уровень 1 (Context)

```mermaid
flowchart TB
    patient([Пациент<br/>веб/мобильный клиент])
    admin([Администратор клиники])
    system[[MedBook<br/>система записи к врачу]]
    mail[Почтовый / SMS-шлюз<br/><i>внешняя система, эмулируется</i>]
    patient -->|ищет врачей, записывается, отменяет| system
    admin -->|ведёт каталог и расписание| system
    system -->|уведомления о записи и отмене| mail
    mail -->|email / SMS| patient
```

## 4. C4 — уровень 2 (Container)

```mermaid
flowchart TB
    client([Клиент]) -->|HTTPS :8443| waf

    subgraph PUBLIC[Зона Public — edge_net]
      waf[WAF nginx + ModSecurity CRS<br/>TLS, ACL, rate guard]
    end
    subgraph INGRESS[ingress_net]
      gw[API Gateway nginx<br/>JWT, request id]
      rg[Rate guard]
      waf --> gw
      waf --> rg
    end

    subgraph INTERNAL[Зона Internal — app_net]
      lb[HAProxy<br/>active checks, RR]
      fe[frontend<br/>nginx + HTML/JS<br/>веб-интерфейс]
      auth[auth-service<br/>FastAPI<br/>регистрация, JWT]
      cat[catalog-service ×2<br/>FastAPI<br/>врачи, клиники]
      app[appointment-service ×2<br/>FastAPI<br/>слоты, записи, outbox]
      notif[notification-service<br/>FastAPI<br/>consumer]
    end

    subgraph DATA[Зона Data — db_net / cache_net / mq_net]
      pg[(PostgreSQL primary<br/>auth_db, catalog_db,<br/>appointment_db, notification_db)]
      pgr[(PostgreSQL replica<br/>hot standby)]
      redis[(Redis<br/>кэш)]
      mq[[RabbitMQ: кластер из 3 узлов<br/>medbook.events → notification.appointments<br/>quorum-очереди + DLQ]]
      bk[backup<br/>pg_dump]
    end

    gw -->|/ статика| fe
    gw -->|GET /auth/verify| auth
    gw --> lb
    lb --> cat
    lb --> app
    gw --> notif
    app -->|sync HTTP, timeout+retry| cat
    auth -->|SQL| pg
    cat -->|SQL| pg
    app -->|SQL, ACID| pg
    notif -->|SQL| pg
    pg -. async streaming replication .-> pgr
    cat -->|cache-aside| redis
    app -->|кэш слотов| redis
    app -->|publish appointment.*| mq
    mq -->|consume| notif
    bk -->|pg_dump| pgr
    subgraph OPS[Наблюдаемость]
      prom[Prometheus] --> graf[Grafana]
      prom --> alert[Alertmanager]
      collect[Docker log collector] --> ls[Logstash]
      ls --> es[Elasticsearch] --> kib[Kibana]
      ls --> receiver[Webhook receiver]
      alert --> receiver
    end
    cat -. metrics .-> prom
    waf -. stdout .-> collect
    gw -. stdout .-> collect
    notif -. stdout .-> collect
```

## 5. Владение данными (database-per-service)

| Сервис | БД | Источник истины для | Как получают другие |
|---|---|---|---|
| auth-service | `auth_db` | пользователи, роли, хэши паролей | JWT (субъект), актуальная роль из БД через gateway |
| catalog-service | `catalog_db` | врачи, специальности, клиники | `GET /catalog/*`, `GET /internal/doctors/{id}` |
| appointment-service | `appointment_db` | слоты, записи, idempotency keys, outbox | API, события `appointment.*` |
| notification-service | `notification_db` | отправленные уведомления | `GET /notifications/me` |

У каждого сервиса свой пользователь PostgreSQL, `CONNECT` к чужим БД отозван (`infra/postgres/primary/init.sh`).
Имя врача и клиника **денормализованы** в слот при создании расписания: запись на приём не зависит
от доступности catalog-service.

## 6. Ключевые сценарии

### Запись на приём

```mermaid
sequenceDiagram
    autonumber
    participant C as Клиент
    participant G as Gateway
    participant A as auth-service
    participant S as appointment-service
    participant DB as appointment_db
    participant R as Redis
    participant MQ as RabbitMQ
    participant N as notification-service

    C->>G: POST /appointments {slot_id}<br/>Authorization: Bearer JWT<br/>Idempotency-Key: K
    G->>A: GET /auth/verify (подзапрос)
    A-->>G: 200 X-User-Id, X-User-Role
    G->>S: POST /appointments + X-User-* + X-Request-ID
    S->>DB: BEGIN
    S->>DB: INSERT idempotency_keys(K) ON CONFLICT DO NOTHING
    S->>DB: UPDATE slots SET status='booked' WHERE id=? AND status='free'
    S->>DB: INSERT appointments
    S->>DB: INSERT outbox(appointment.created)
    S->>DB: UPDATE idempotency_keys SET response=...
    S->>DB: COMMIT
    S->>R: DEL slots:{doctor}:{date}
    S-->>G: 201 Created
    G-->>C: 201 + X-Request-ID
    Note over S,MQ: фоновый outbox relay
    S->>DB: SELECT ... FROM outbox FOR UPDATE SKIP LOCKED
    S->>MQ: publish (persistent, publisher confirm)
    S->>DB: UPDATE outbox SET published_at
    MQ->>N: appointment.created
    N->>N: INSERT notifications ON CONFLICT(event_id) DO NOTHING → «отправка»
    N-->>MQ: ack
```

### Согласованность (по модели семинара 3)

| Компонент | Источник истины | Внутри сервиса | Между сервисами |
|---|---|---|---|
| appointment-service | состояние слота и записи | ACID: проверка+фиксация одним `UPDATE ... WHERE status='free'`, частичный уникальный индекс, идемпотентность по `Idempotency-Key` | события через outbox → eventual consistency для уведомлений |
| Кэш слотов (Redis) | — (витрина) | TTL 30 с + инвалидация | витрина может кратко показать занятый слот как свободный → при записи честный `409` от источника истины |
| catalog-service | врачи | ACID на запись, кэш на чтение | данные врача копируются в слот (снимок) |
| notification-service | уведомления | дедупликация по `event_id` | eventual: уведомление приходит через ~1 с |

**Отмена записи** — компенсирующее действие (бизнес-отмена, а не rollback): запись → `cancelled`,
слот → `free`, событие `appointment.cancelled`. Отмена идемпотентна.

**Почему Transactional Outbox.** Если писать в БД и публиковать в брокер двумя независимыми действиями,
то при падении между ними получим запись без уведомления (или уведомление без записи). Событие
записывается в таблицу `outbox` в той же транзакции, что и запись, а отдельный процесс доставляет его
в RabbitMQ (at-least-once). Потребитель идемпотентен, поэтому повторная доставка безопасна.

## 7. API Gateway: что на нём и что нет

| На gateway (пограничное) | В сервисах (доменное) |
|---|---|
| Аутентификация (валидность JWT) | Авторизация по роли (`admin`, `patient`) |
| Rate limiting, лимит тела 64 КБ, таймауты | Контекстная авторизация: «это ваша запись?» |
| Request ID, JSON access-лог | Бизнес-правила и инварианты |
| Балансировка по репликам, retry на другую реплику (только идемпотентные) | Идемпотентность POST по ключу |
| Скрытие внутренних путей (`/internal`, `/metrics`) | |

## 8. Наблюдаемость

* **Сквозной trace id:** gateway генерирует `X-Request-ID`, сервисы пишут его в каждый лог, передают
  в HTTP-вызовы и в заголовки сообщений RabbitMQ (`x-request-id`). Одну запись можно проследить:
  `docker compose logs | grep <request_id>`.
* **Структурные логи** (JSON): `request_id`, `route`, `status`, `duration_ms`, `user_id`,
  бизнес-поля (`appointment_id`, `slot_id`, `event_id`).
* **Метрики** (`/metrics`, Prometheus): 4 золотых сигнала + `appointments_booking_total{result}`,
  `outbox_pending_events`, `cache_operations_total{result}`, `notification_messages_total{result}`.
* **Алерты:** `infra/prometheus/alerts.yml`.
