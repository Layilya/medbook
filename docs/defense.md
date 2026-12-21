# Сценарий итоговой защиты (этапы 1–10)

Перед защитой выполнить README 1–6. Команды запускать в PowerShell в корне проекта. Снимать **реальные** скриншоты, не подставлять ожидаемые результаты как измеренные.

## Порядок показа

| Этап | Команда / окно | Что показать преподавателю и зафиксировать |
|---|---|---|
| 1 | README, docs/architecture.md | MedBook: проблема онлайн-записи, роли, границы ответственности, инвариант один слот — одна запись |
| 2 | `docker compose ps`, сайт, `curl.exe --cacert certs/public/ca.crt https://localhost:8443/hello` | Развёрнутый web UI, 4 самостоятельных FastAPI-сервиса + frontend, Compose, ответ hello |
| 3 | `py -3 scripts/demo.py` | CRUD, HIT/MISS, транзакция, идемпотентность и конкурентная запись, уведомление из RabbitMQ |
| 4 | `py -3 scripts/defense.py rules`, `network`, `break-rule` | Сети и реальные правила, OPEN vs BLOCKED; снятие легитимного соединения даёт 5xx, после возврата 200 |
| 5 | `py -3 scripts/defense.py backup`; `broker-failover`; `db-failover --confirm` последним | pg_dump + SHA256 + пробное восстановление, смена лидера RabbitMQ с новой записью и уведомлением, primary убит/standby promoted и фактическое время до успешной записи |
| 6 | `py -3 scripts/defense.py balance`; `docker compose --profile tools run --rm --no-deps loadtest`; `py -3 scripts/defense.py replica-failure` | два backend, RPS, ошибки, p95, вывод k6, при остановке одной реплики запросы идут в оставшуюся |
| 7 | `py -3 scripts/defense.py rbac`, `acl`, `tls`, при необходимости `rotate-tls` | создание пользователя, 403 → 200 при назначении admin → 403 при отзыве, ACL allowed IP 200/denied 403, TLS с CA, новый serial и CRL |
| 8 | `py -3 scripts/defense.py waf` | обычный запрос 200, SQLi 403, XSS 403, 10×200 и 11-й 429 в строгом общем режиме, ID правил CRS в логах |
| 9 | `py -3 scripts/defense.py monitoring`, Prometheus Targets / Grafana | targets всех основных источников UP, дашборды «MedBook — золотые сигналы» и «MedBook — инфраструктура и HA», графики после k6 |
| 10 | `py -3 scripts/defense.py security`, `py -3 scripts/defense.py kibana`, Kibana Discover и webhook | сгенерированный warning FailedLogin и critical ServiceHTTPFailure, поиск логов по container_service, status, request_id, доставленные уведомления |

В строках с несколькими короткими сценариями команды полностью имеют вид `py -3 scripts/defense.py <сценарий>`. Запускать по очереди, читать вывод; не продолжать при FAIL/traceback. Строгий WAF временно включает общий 10/мин, поэтому закрой UI и останови параллельные тесты; по окончании normal восстановится. Не выполняй k6 или аварийные сценарии до проверки базового приложения.

## Что показывать в Grafana

1. Войди в http://localhost:3000, логин admin, пароль GRAFANA_PASSWORD.
2. Dashboards → папка MedBook → «MedBook — золотые сигналы» (HTTP traffic, errors, p95, saturation, outbox/DLQ).
3. «MedBook — инфраструктура и HA»: PostgreSQL, Redis, RabbitMQ, HAProxy, NGINX, Linux node и HTTP probes.
4. Prometheus http://localhost:19090/targets — UP для всех основных exporters и FastAPI DNS discovery.
5. Во второй вкладке PowerShell запусти нагрузку. Можно изменить интенсивность: `$env:VUS="20"; $env:DURATION="60s"; docker compose --profile tools run --rm --no-deps loadtest`. После: `Remove-Item Env:VUS,Env:DURATION`.
6. Зафиксируй фактические RPS, p95, error rate. Порог k6: p95 <500 ms, доля ошибок <1%; это целевой порог, не измерение.
7. Для технического алерта останови Redis на 1 минуту (не DB): `docker compose stop redis`. Посмотри Prometheus Alerts, Alertmanager и http://localhost:18080/alerts. Верни Redis: `docker compose start redis`.

## Что показывать в Kibana

1. Дождись полной готовности security profile.
2. `py -3 scripts/defense.py security` — генерирует проверочные события (нужен пустой лимит login), останавливает/возвращает только обе реплики каталога, ждёт доставки уведомлений.
3. `py -3 scripts/defense.py kibana` создаёт два data views. Если данные ещё не появились, подожди и повтори команду; вручную: Stack Management → Data Views → Create data view, pattern medbook-logs-* / medbook-alerts-*, time field @timestamp.
4. Discover → выбрать medbook-logs → Last 15 minutes. Фильтры KQL: `container_service: "gateway"`, `container_service: "waf"`, `container_service: "auth-service"`. Для связи событий используй request_id.
5. Выбрать medbook-alerts, фильтр `severity: "warning"` или `severity: "critical"`, `alert_rule: "FailedLogin"` или `alert_rule: "ServiceHTTPFailure"`. Открыть http://localhost:18080/alerts и показать полученные записи.
6. В новой панели Discover проверь отдельные контейнеры: Postgres, Redis, RabbitMQ, backup, HAProxy, frontend, exporters, Prometheus etc. Сборщик не имитирует событие, а считывает Docker stdout/stderr. Не все компоненты пишут новые логи каждую минуту; увеличь диапазон времени.

## Скриншоты для финальной презентации

| № | Снимок | Подпись |
|---|---|---|
| 1 | UI врача/слоты/записи | Основной бизнес-сценарий |
| 2 | docker compose ps | Развёрнутые контейнеры, по две реплики |
| 3 | demo.py | CRUD + кэш + уведомления, 1 победитель гонки |
| 4 | rules/network/break-rule | Сегменты и OPEN/BLOCKED/5xx/200 |
| 5 | backup и RabbitMQ | Проверка восстановления и смена лидера |
| 6 | k6 summary, HAProxy balance | Фактический RPS, p95, ошибки, распределение |
| 7 | RBAC, ACL, TLS | 403/200/403, IP allow/deny, сертификат |
| 8 | WAF три правила | 200/403/429 + реальные WAF logs |
| 9 | Prometheus Targets, два Grafana dashboard | Метрики всех систем под нагрузкой |
| 10 | Kibana Discover и webhook | Warning и Critical с временем |
| 11 | DB failover | Репликация, primary stopped, standby promoted, успешная запись и RTO |

Зафиксируй значения в docs/results-template.md. Если какой-либо тест не пройден, сначала исправить причину, а не представлять ожидаемый результат как фактический.

## Краткие ответы на вопросы

- Почему HAProxy, если есть NGINX? WAF и gateway отвечают за пограничную защиту, JWT и маршрутизацию, HAProxy — активная проверка health и балансировка пула реплик независимо от gateway.
- Почему не Kubernetes? Docker Compose разрешён заданием, повторяемая локальная топология без тяжёлого оркестратора. Реплики контейнеров на одном ПК не эквивалентны разным ВМ.
- Почему Outbox? Транзакция делает запись и событие атомарно. Relay публикует с подтверждением, consumer дедуплицирует event_id.
- Почему ограничение WAF 10/мин не всегда глобальное? Это жёсткий экзаменационный режим; обычная UI-нагрузка требует большего общего лимита. Строгий режим проверяется глобально, на login и /waf-check строго всегда.
- Почему failover вручную? В лаборатории ручной fencing и promote, автоматизировать на проде можно контроллером с quorum и fencing; самопроизвольный promote рискует split-brain.
- Чем технический мониторинг отличается от SIEM? Prometheus — числовые метрики и правила доступности/производительности. SIEM — журнальные события, поиск и классификация угроз, корреляция request_id; оба доставляют уведомления.
