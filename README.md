# MedBook — итоговый учебный стенд

Сервис записи к врачу. 
## 1. Установить на Windows 10/11

1. Установи [Docker Desktop](https://www.docker.com/products/docker-desktop/) — WSL 2 backend, Linux containers. Если установщик попросит перезагрузку, перезагрузись.
2. Установи [Python 3](https://www.python.org/downloads/windows/) (3.11+); выбери установку Python Launcher, по возможности Add Python to PATH.
3. Открой Docker Desktop и дождись «Engine running». В PowerShell проверь:

```powershell
docker version
docker compose version
py -3 --version
```

Если отсутствует WSL 2: открой PowerShell от администратора, выполни `wsl --install`, перезагрузись и при необходимости `wsl --update`. Не запускай команды на чужом сервере.

Для полного стенда рекомендуются 16 ГБ оперативной памяти компьютера (около 8–10 ГБ доступны WSL/Docker), 4+ ядра, ~20 ГБ свободного места для образов и тестовых данных. На 8 ГБ ОЗУ лучше сначала запустить базовый и технический профили, затем ELK. Первый запуск зависит от сети и может занять несколько минут или дольше.

## 2. Распаковать и подготовить

Распакуй архив в отдельную папку, например `C:\medbook-final`. В папке проекта должен находиться `docker-compose.yml`. В PowerShell:

```powershell
cd C:\medbook-final
py -3 scripts/setup.py
```

Если архив распаковался в дополнительную вложенную папку, перейди именно в неё.
Скрипт создаёт локальный `.env` со случайными паролями, собирает WAF и выпускает локальный CA и серверный HTTPS-сертификат (без установки OpenSSL в Windows). Повторный запуск сохраняет существующие пароли и сертификаты.

**Не копируй поверх старого проекта.** У итогового стенда отдельное имя Compose project: `medbook-final`; он создаёт собственные тома и новые демонстрационные данные, не переиспользует БД промежуточного проекта. Если старый стенд запущен, зайди в старую папку и выполни `docker compose --profile monitoring down` (без -v), чтобы освободить порты и сохранить старые данные. Не удаляй старые тома. Запускай итоговый проект из отдельной папки.

## 3. Запустить весь стенд

Рекомендуемый поэтапный старт:

```powershell
docker compose up -d --build --wait
docker compose ps
docker compose --profile monitoring up -d --build --wait
docker compose --profile monitoring --profile security up -d --build
docker compose ps
```

Либо сразу всё одной командой:

```powershell
docker compose --profile monitoring --profile security up -d --build
```

Профили:
- без профиля — приложение, WAF, HAProxy, БД, Redis, RabbitMQ, бэкап;
- monitoring — Prometheus, Grafana, exporters, Alertmanager, webhook;
- security — Elasticsearch, Logstash, Kibana, сборщик логов, webhook;
- host-metrics — необязательный cAdvisor (требует повышенных прав; может не работать на Docker Desktop; для экзамена основные Linux-метрики уже у node-exporter);
- tools — одноразовые TLS / k6 / ACL команды, НЕ включать при обычном старте.

Подожди готовности всех основных сервисов (healthy, где задан healthcheck; Up у остальных). ELK особенно долго стартует. При сбое см. раздел 9.

## 4. Открыть сайт и войти

Приложение: **https://localhost:8443**. HTTP на http://localhost:8080 только перенаправляет на HTTPS.
Для браузера рекомендуется доверить локальному CA именно на своём учебном ПК (не копировать CA private key, не ставить CA на чужие машины). В PowerShell:

```powershell
certutil -user -addstore Root certs\public\ca.crt
```

После добавления перезапусти браузер и открой https://localhost:8443. Скрипты Python проверяют CA из файла напрямую и не требуют изменения Windows trust store. По окончании курса CA можно удалить из «Доверенных корневых центров сертификации» пользователя через `certmgr.msc` (MedBook Local Training CA); не удаляй другие CA.

Админ — `ADMIN_EMAIL` (по умолчанию admin@medbook.local), пароль — значение `ADMIN_PASSWORD` из файла `.env`. Посмотри локально:

```powershell
Get-Content .env | Select-String '^ADMIN_(EMAIL|PASSWORD)='
```

Не публикуй этот вывод и не вставляй его в презентацию. Обычный пациент регистрируется через UI. Первые врачи создаются автоматически. Войди администратором, создай слоты на завтра; затем выйди и зарегистрируй пациента, выбери врача, запишись, открой уведомления и отмени запись. В админке есть создание пользователей и изменение ролей.

## 5. Интерфейсы

| Сервис | Адрес | Вход |
|---|---|---|
| MedBook | https://localhost:8443 | роли admin / patient |
| Grafana | http://localhost:3000 | admin / GRAFANA_PASSWORD из .env |
| Prometheus | http://localhost:19090/targets | local |
| Alertmanager | http://localhost:19093 | local |
| Kibana | http://localhost:5601 | local |
| Webhook уведомления | http://localhost:18080/alerts | local JSON |
| RabbitMQ management | http://localhost:15672, :15673, :15674 | RABBITMQ_USER / RABBITMQ_PASSWORD |

Все опубликованные порты ограничены 127.0.0.1. Базы и приложения не публикуют свои внутренние порты. Технические интерфейсы ELK / monitoring не являются production-сервисами с полной аутентификацией и TLS; только локальный стенд с синтетическими данными.

## 6. Проверить конфигурацию и бизнес-логику

```powershell
docker compose --profile monitoring --profile security config --quiet
docker compose exec -T waf nginx -t
docker compose exec -T gateway nginx -t
docker compose exec -T haproxy haproxy -c -f /usr/local/etc/haproxy/haproxy.cfg
docker compose exec -T prometheus promtool check config /etc/prometheus/prometheus.yml
py -3 -m unittest discover -s tests -v
py -3 scripts/demo.py
```

Последняя команда показывает полный сценарий: каталог + cache HIT, создание расписания, регистрация, права, транзакция, идемпотентность, гонка за слот, IDOR, асинхронное уведомление, отмена и DELETE. Создаёт синтетические записи и отдельного тестового врача при каждом запуске. Если сработал лимит входа, подожди 60 секунд.

## 7. Проверки этапов 4–10

Порядок защиты и ожидаемые результаты подробно в [docs/defense.md](docs/defense.md). Все команды предназначены для PowerShell.

```powershell
py -3 scripts/defense.py rules
py -3 scripts/defense.py network
py -3 scripts/defense.py break-rule
py -3 scripts/defense.py balance
docker compose --profile tools run --rm --no-deps loadtest
py -3 scripts/defense.py replica-failure
py -3 scripts/defense.py rbac
py -3 scripts/defense.py acl
py -3 scripts/defense.py tls
py -3 scripts/defense.py waf
py -3 scripts/defense.py monitoring
py -3 scripts/defense.py backup
py -3 scripts/defense.py security
py -3 scripts/defense.py kibana
py -3 scripts/defense.py broker-failover
```

**PostgreSQL failover запускай последним**: изменяет топологию БД. Старый primary останавливается и ограждается, standby повышается до primary; скрипт измеряет реальный RTO по успешной записи.

```powershell
py -3 scripts/defense.py db-failover --confirm
```

После этого нельзя просто запускать старый primary — split-brain. Для учебного стенда с нуля см. раздел 10. Не запускай этот сценарий на данных, которые нельзя потерять.

## 8. Что реализовано

| Этап | Реализация | Проверка |
|---|---|---|
| 1 | Предметная область, C4, инварианты | docs/architecture.md |
| 2 | 4 FastAPI-сервиса + frontend, /hello, Compose | docker compose ps, demo.py |
| 3 | SQL, Redis, RabbitMQ, outbox, CRUD | demo.py |
| 4 | 8 Docker-сетей, правила изоляции, запрет легитимного потока | rules/network/break-rule |
| 5 | PostgreSQL standby, RabbitMQ quorum, backup+restore, SLO/RTO/MTTR | backup/broker-failover/db-failover |
| 6 | HAProxy, 2+2 реплики, active health checks, k6 | balance/loadtest/replica-failure |
| 7 | RBAC с актуальной ролью из DB, IP ACL, TLS CA и ротация/CRL | rbac/acl/tls/rotate-tls |
| 8 | ModSecurity + OWASP CRS SQLi/XSS, точный rate guard | waf |
| 9 | Prometheus, Grafana, exporters, Alertmanager | monitoring, Grafana MedBook |
| 10 | Docker stdout/stderr → collector → Logstash → Elasticsearch → Kibana, предупреждения и критические события → webhook | security/kibana |

Сведения о безопасности, ограничениях, архитектуре и правилах — [docs/security.md](docs/security.md), [docs/architecture.md](docs/architecture.md), [docs/reliability.md](docs/reliability.md).

### Важные особенности демонстрации

- 10 запросов в скользящую минуту на IP всегда действует для `/auth/login` и `/waf-check`. Для нормальной работы сайта общий лимит 1200/мин. `defense.py waf` включает строгий глобальный лимит 10/мин для **всех** входящих запросов на время проверки и восстанавливает нормальный режим даже при ошибке. Перед проверкой закрой вкладки MedBook; 10 запросов ожидаются 200, 11-й — 429. Не утверждай, что глобальный 10/мин постоянно активен в обычном режиме.
- k6 работает из внутренней сети на Gateway → HAProxy → каталог (не через строгий внешний WAF). Это сознательно раздельные тесты пропускной способности backend и пограничной защиты. Порог p95 500 мс и errors 1% — цели, а не готовые измерения.
- SIEM: предупреждение на неудачный вход/ACL/WAF/rate limit; критический алерт при HTTP 5xx. Правило порога по логинам в этой версии не агрегирует попытки — предупреждение возникает на каждую ошибку входа. Уведомления реально доставляются на локальный webhook; технические алерты отдельно направляет Alertmanager.
- Сборщик читает журналы Docker через Unix socket. Это привилегированный доступ к Docker API даже при bind mount :ro; не размещать на production/публичном хосте. Сборщик выполняет GET только и не имеет внешних портов, но это не полноценная граница безопасности.
- Для свежего стенда ELK security выключена ради локальной демонстрации, Kibana доступна только с localhost, Elasticsearch не опубликован. Не использовать реальные медицинские данные. Redis cache, WAF и gateway не высокодоступны, БД и брокер дублированы на одном физическом ПК, отказ целого ПК не покрывается.

## 9. Если что-то не запускается

```powershell
docker compose ps -a
docker compose logs --tail 100 waf gateway haproxy
docker compose logs --tail 100 postgres postgres-replica
docker compose logs --tail 100 rabbitmq1 rabbitmq2 rabbitmq3
docker compose logs --tail 100 elasticsearch kibana logstash log-collector
```

- Если команда `docker` не видит daemon — запусти Docker Desktop, убедись, что Linux containers, проверь `docker context ls`.
- Если ошибка `vm.max_map_count` у Elasticsearch: при запущенном WSL2/Docker Desktop проверь `wsl -d docker-desktop -u root sysctl vm.max_map_count`. При значении меньше 262144 выполни `wsl -d docker-desktop -u root sysctl -w vm.max_map_count=262144`, затем повторный `docker compose --profile monitoring --profile security up -d`. В некоторых версиях Docker Desktop параметр задаётся в .wslconfig; не переустанавливай систему.
- Если Docker сообщает нехватку RAM, выдели больше WSL/Docker либо запускай профили последовательно; ELK использует ~2–3+ ГБ. Не запускай cAdvisor без необходимости.
- Если порт занят — останови конфликтующий локальный сервис (не старые БД без бэкапа). Основной порт 8443, HTTP redirect 8080, Grafana 3000.
- Если IP ACL блокирует админку на Windows, посмотри `docker compose logs --tail 30 waf`, найди адрес `remote_addr` отклонённого запроса; добавь **только конкретный адрес** в `infra/waf/acl.conf`, перед `deny all;`, затем `docker compose exec -T waf nginx -t` и `docker compose exec -T waf nginx -s reload`. Не ставь allow all. Тестовые адреса .10/.11 оставь разными.
- Если подсеть 172.29.231.0/24 конфликтует с VPN или уже занята, отключи VPN либо согласованно поменяй subnet, статические IP ACL-клиентов и allow-list, затем пересоздай сети.
- Если WAF блокирует обычный ввод, посмотри ID CRS в `docker compose logs waf`; не отключай весь WAF. Настраивай узкие исключения только для проверенного ложного срабатывания.
- Если Kibana не готова, дождись Elasticsearch и Logstash, посмотри `docker compose logs --tail 100 log-collector`. После появления событий выполни `py -3 scripts/defense.py kibana`.
- Если Docker на Windows не даёт читать `/var/run/docker.sock` или host mounts node-exporter, проверь режим Linux containers/WSL2. В зависимости от настроек Docker Desktop может потребоваться запуск проекта из WSL-дистрибутива. Node exporter измеряет Linux-VM Docker, не нативный Windows-хост.
- Если failover или break-rule оборваны, верни только отключённую сетевую связь (а не старый primary после promote). Посмотри docker logs и docker inspect. Не удаляй данные для простого исправления ошибки.

## 10. Остановка, сохранение, очистка

Обычная остановка сохраняет тома:

```powershell
docker compose --profile monitoring --profile security --profile host-metrics down
```

Для продолжения `docker compose --profile monitoring --profile security up -d --build`.

**Только для чистого учебного стенда, после согласия на потерю данных:** команда ниже удаляет все Docker volumes проекта (PostgreSQL, RabbitMQ, Grafana, Elasticsearch и уведомления). Файлы ./backups и сертификаты на хосте сохраняются. После failover старый primary не стартовать до пересоздания.

```powershell
docker compose --profile monitoring --profile security --profile host-metrics down -v
docker compose --profile monitoring --profile security up -d --build
```

Исходники можно отправлять преподавателю; не включай .env, certs/private/, server.key, бэкапы с данными, скриншоты паролей. Для итоговой презентации нужны реальные скриншоты после твоего запуска; список в docs/defense.md.
